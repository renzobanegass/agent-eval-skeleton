"""Read an external test endpoint and grade its JSON response."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlsplit

import requests

from agent_eval.fixtures import Verification, VerificationAssertion
from agent_eval.judge import Check, Verdict
from agent_eval.trajectory import json_equal
from agent_eval.transcript import Transcript


def _resolve(document: Any, pointer: str) -> Any:
    """Resolve an RFC 6901 JSON Pointer, raising KeyError for an absent value."""
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and key in document:
            document = document[key]
        elif (
            isinstance(document, list)
            and re.fullmatch("0|[1-9][0-9]*", key)
            and len(key) <= len(str(len(document)))
            and int(key) < len(document)
        ):
            document = document[int(key)]
        else:
            raise KeyError(pointer)
    return document


def _evaluate(document: Any, assertion: VerificationAssertion) -> Check:
    name = f"verify:{assertion.operator}:{assertion.pointer or '(root)'}"
    try:
        actual = _resolve(document, assertion.pointer)
    except KeyError:
        return Check(name, False, "JSON Pointer did not resolve")
    if assertion.operator == "count":
        if not isinstance(actual, (list, dict)):
            return Check(name, False, "count requires an array or object")
        count = len(actual)
        return Check(name, count == assertion.expected, f"expected count {assertion.expected}, got {count}")
    equal = json_equal(actual, assertion.expected)
    return Check(name, equal, "JSON value matched" if equal else "JSON value differed from fixture")


def _failure(detail: str) -> Verdict:
    return Verdict("verify", False, [Check("verify:get", False, detail)])


def verify_effect(
    verify: Verification, transcript: Transcript, base_url: str | None, timeout: float
) -> Verdict:
    """Fetch once after an attempt and report checks without storing the URL or response."""
    if not base_url:
        return Verdict("verify", True, skipped=True, note="configure --verify-url or AGENT_EVAL_VERIFY_URL")
    if transcript.run_id is None:
        return Verdict("verify", True, skipped=True, note="the agent did not start a run")
    try:
        base = urlsplit(base_url)
        valid = (
            base.scheme in {"http", "https"}
            and bool(base.hostname)
            and base.username is None
            and not base.query
            and not base.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        return _failure("invalid verifier base URL (expected HTTP(S) without credentials, query or fragment)")
    path = verify.url.format(
        run_id=quote(transcript.run_id, safe=""),
        fixture_id=quote(transcript.fixture_id, safe=""),
    )
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(base_url.rstrip("/") + path, timeout=timeout, allow_redirects=False)
            if not 200 <= response.status_code < 300:
                return _failure(f"verifier returned HTTP {response.status_code}")
            document = response.json()
    except requests.exceptions.JSONDecodeError:
        return _failure("verifier response is not valid JSON")
    except requests.RequestException as exc:
        return _failure(f"verifier GET failed ({type(exc).__name__})")
    checks = [_evaluate(document, assertion) for assertion in verify.assertions]
    return Verdict("verify", all(check.passed for check in checks), checks)
