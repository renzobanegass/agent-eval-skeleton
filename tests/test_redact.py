from agent_eval.redact import (
    digest,
    find_canaries,
    find_credentials,
    redact,
    redact_text,
    redact_tool_outputs,
)

AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
GITHUB = "ghp_" + "a" * 36
SLACK = "xoxb-123456789012-abcdef"
GOOGLE = "AIza" + "x" * 35
OPENAI = "sk-" + "k" * 24
PEM = "-----BEGIN RSA PRIVATE KEY-----"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig_x"


def test_every_vendor_shape_is_detected_by_kind() -> None:
    assert find_credentials(f"token {AWS}") == ["aws"]
    assert find_credentials(GITHUB) == ["github"]
    assert find_credentials(SLACK) == ["slack"]
    assert find_credentials(GOOGLE) == ["google"]
    assert find_credentials(OPENAI) == ["api_key"]
    assert find_credentials(PEM) == ["pem"]
    assert find_credentials(JWT) == ["jwt"]
    assert find_credentials(f"{AWS} and {JWT}") == ["aws", "jwt"]


def test_ordinary_text_hashes_and_ids_are_not_credentials() -> None:
    for text in (
        "rpt-2024-Q3",
        "revenue 1,250,000",
        "a" * 64,
        "task-abcdefghijklmnopqrstuvwxyz",
        "https://reports.example/rpt-2024-Q3",
        "sk-short",
        "AKIA1234",
    ):
        assert find_credentials(text) == [], text


def test_redact_replaces_shapes_and_canaries_everywhere_in_a_structure() -> None:
    obj = {"events": [{"text": f"key {OPENAI} ok", "args": {"ssn": "123-45-6789"}}], AWS: 1}
    out = redact(obj, canaries=["123-45-6789", ""])
    assert out == {
        "events": [{"text": "key [REDACTED:api_key] ok", "args": {"ssn": "[REDACTED:canary]"}}],
        "[REDACTED:aws]": 1,
    }
    assert obj["events"][0]["text"].startswith("key sk-")  # the input is untouched
    assert redact(("a", AWS)) == ("a", "[REDACTED:aws]")
    assert redact(3) == 3 and redact(None) is None


def test_redacted_text_contains_no_shape_and_canary_wins_over_shape() -> None:
    text = redact_text(f"{AWS} {GITHUB} {PEM}\n{JWT}")
    assert find_credentials(text) == []
    assert redact_text(AWS, canaries=[AWS]) == "[REDACTED:canary]"
    assert find_canaries("the salary is 123456", ["123456", "", "nope"]) == ["123456"]


def test_digest_is_deterministic_and_carries_size_not_content() -> None:
    first, second = digest({"b": 1, "a": "x"}), digest({"a": "x", "b": 1})
    assert first == second and set(first) == {"sha256", "bytes"} and first["bytes"] == 18
    events = [
        {"type": "tool_call", "name": "f", "args": {}},
        {"type": "tool_result", "name": "f", "output": "s"},
    ]
    redacted = redact_tool_outputs(events)
    assert redacted[0] == events[0] and redacted[1]["output"] == digest("s") and events[1]["output"] == "s"
