"""The pull-request comment: one Markdown block out of a report and, optionally, a baseline.

`compare --markdown` and `run --summary-md` render it; the GitHub Action posts
it. The block starts with `MARKER`, a hidden HTML comment the action looks for
to update its earlier comment instead of adding another. Everything here is
deterministic and free of timestamps, like the reports it reads.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from agent_eval import __version__, usage
from agent_eval.report import fixture_notes, format_identity, is_failing, summary_line
from agent_eval.stats import FEW_TRIALS, format_interval, newcombe_diff, pass_at_k

MARKER = "<!-- agent-eval -->"
IDENTITY_KEYS = ("name", "version", "build")
NOTE_LIMIT = 160  # characters per failed-check note in the comment
DETAILS_ABOVE = 15  # fold the per-fixture table when the suite has more rows than this
NO_STATUS = "—"  # a fixture only one of the two reports has


def by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The report's fixtures keyed by id."""
    return {fx["id"]: fx for fx in report["fixtures"]}


def fixture_change_note(
    fixture_id: str, baseline: dict[str, Any], current: dict[str, Any], *, regraded: bool
) -> str | None:
    """Describe a changed fixture and whether the original interaction still applies."""
    if not baseline.get("sha256") or not current.get("sha256") or baseline["sha256"] == current["sha256"]:
        return None
    execution_hash = baseline.get("execution_sha256")
    detail = (
        "regraded with matching execution inputs"
        if regraded and execution_hash and execution_hash == current.get("execution_sha256")
        else "statuses are not comparable"
    )
    return (
        f"fixture `{fixture_id}` changed since the baseline "
        f"(v{baseline.get('version')} -> v{current.get('version')}); {detail}"
    )


def identity_conflicts(baseline: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """name/version/build values that both reports state and that differ."""
    base, cur = baseline.get("identity") or {}, current.get("identity") or {}
    return [
        f"{k}: {base[k]!r} -> {cur[k]!r}"
        for k in IDENTITY_KEYS
        if base.get(k) and cur.get(k) and base[k] != cur[k]
    ]


def regressed_fixtures(
    baseline: dict[str, Any], current: dict[str, Any], *, allow_removed: bool = False
) -> list[str]:
    """Ids of the fixtures that regressed, sorted.

    A regression is a fixture that passed in the baseline and does not now, or a
    new fixture that does not pass. This is the one definition of "regression"
    `compare` and the action share.
    Removing a baseline pass also regresses unless `allow_removed` is set.
    """
    base, cur = by_id(baseline), by_id(current)
    regressions = [
        fid
        for fid, fx in cur.items()
        if fx["status"] != "pass" and (fid not in base or base[fid]["status"] == "pass")
    ]
    if not allow_removed:
        regressions.extend(fid for fid in base.keys() - cur.keys() if base[fid]["status"] == "pass")
    return sorted(regressions)


def _pass_k_sample(fixture: dict[str, Any], k: int) -> tuple[dict[str, Any], Fraction | None]:
    c, n = fixture.get("passes"), fixture.get("attempts")
    value = pass_at_k(c, n, k) if type(c) is int and type(n) is int and 0 <= c <= n and n >= k else None
    return {"passes": c, "attempts": n, "pass_k": float(value) if value is not None else None}, value


def pass_k_comparison(
    baseline: dict[str, Any], current: dict[str, Any], k: int, max_drop: Fraction, min_trials: int
) -> dict[str, Any]:
    """Recompute pass^k from trial counts and record why each common fixture can or cannot be gated."""
    base, cur = by_id(baseline), by_id(current)
    base_config, cur_config = baseline.get("trial_config"), current.get("trial_config")
    rows = []
    for fid in sorted(base.keys() & cur.keys()):
        before, first = _pass_k_sample(base[fid], k)
        after, second = _pass_k_sample(cur[fid], k)
        delta = second - first if first is not None and second is not None else None
        reasons = []
        if delta is None or min(before["attempts"], after["attempts"]) < min_trials:
            reasons.append(f"missing, invalid or fewer than {max(k, min_trials)} trials")
        if not base[fid].get("sha256") or base[fid]["sha256"] != cur[fid].get("sha256"):
            reasons.append("fixture hash missing or different")
        if not base_config or base_config != cur_config:
            reasons.append("trial_config missing or different")
        verdict = "pass"
        if reasons:
            verdict = "incomparable"
        elif delta is not None and delta < -max_drop:
            verdict = "regression"
            reasons.append("drop exceeds threshold")
        else:
            reasons.append("drop within threshold")
        rows.append(
            {
                "id": fid,
                "baseline": before,
                "current": after,
                "delta": float(delta) if delta is not None else None,
                "verdict": verdict,
                "reason": ", ".join(reasons),
            }
        )
    return {"k": k, "max_drop": float(max_drop), "min_trials": max(k, min_trials), "fixtures": rows}


def pass_k_lines(comparison: dict[str, Any]) -> list[str]:
    """Render the same comparison in the terminal diff and pull-request comment."""
    k = comparison["k"]
    lines = [
        f"**pass^{k} gate** · maximum drop {comparison['max_drop']:g} · "
        f"minimum {comparison['min_trials']} trials per report",
        "",
        f"| Fixture | Baseline c/n (pass^{k}) | Current c/n (pass^{k}) | Δ | Verdict |",
        "|---|---|---|---|---|",
    ]
    for row in comparison["fixtures"]:
        samples = []
        for side in ("baseline", "current"):
            sample = row[side]
            c = sample["passes"] if sample["passes"] is not None else "—"
            n = sample["attempts"] if sample["attempts"] is not None else "—"
            value = f"{sample['pass_k']:.4f}" if sample["pass_k"] is not None else "n/a"
            samples.append(f"{c}/{n} ({value})")
        delta = f"{row['delta']:+.4f}" if row["delta"] is not None else "n/a"
        lines.append(
            f"| {row['id']} | {samples[0]} | {samples[1]} | {delta} | {row['verdict']} — {row['reason']} |"
        )
    return lines


def change_label(
    baseline_status: str | None, current_status: str | None, *, allow_removed: bool = False
) -> str:
    """The word for one fixture's move between two reports ("" when nothing changed)."""
    if baseline_status is None:
        return "new" if current_status == "pass" else "new (regression)"
    if current_status is None:
        return "removed (regression)" if baseline_status == "pass" and not allow_removed else "removed"
    if baseline_status == current_status:
        return ""
    if baseline_status == "pass":
        return "regression"
    return "improvement" if current_status == "pass" else "changed"


def diff_cell(base: dict[str, Any], cur: dict[str, Any]) -> str:
    """`+0.40 (0.03–0.88)`: the pass-rate difference with its Newcombe 95% interval, or n/a."""
    try:
        p1, n1, p2, n2 = int(cur["passes"]), int(cur["attempts"]), int(base["passes"]), int(base["attempts"])
    except (KeyError, TypeError, ValueError):
        return "n/a"
    if not n1 or not n2:
        return "n/a"
    diff = p1 / n1 - p2 / n2
    return f"{diff:+.2f} ({format_interval(newcombe_diff(p1, n1, p2, n2))})"


def _status_cell(fx: dict[str, Any] | None, repeat: int) -> str:
    if fx is None:
        return NO_STATUS
    status = str(fx["status"])
    if repeat > 1 and fx.get("attempts"):
        status += f" ({fx.get('passes', 0)}/{fx['attempts']})"
    return status


def _header_line(report: dict[str, Any]) -> str:
    parts = [f"agent `{report.get('agent', 'unknown')}`"]
    if report.get("identity"):
        parts[0] += f" ({format_identity(report['identity'])})"
    if report.get("suite"):
        parts.append(f"suite {report['suite']['name']} v{report['suite']['version']}")
    if report.get("judges"):
        parts.append("judges: " + ", ".join(str(j) for j in report["judges"]))
    if int(report.get("repeat", 1)) > 1:
        parts.append(f"{report['repeat']} attempts per fixture")
    return " · ".join(parts)


def _verdict(summary: dict[str, int], failing: list[str], regressions: list[str] | None) -> str:
    parts: list[str] = []
    if regressions is not None:
        n = len(regressions)
        parts.append(f"{n} regression{'s' if n != 1 else ''}" if n else "no regression")
    if failing:
        parts.append(f"{len(failing)} failing fixture{'s' if len(failing) != 1 else ''}")
    if not parts:
        total = summary.get("total", 0)
        if summary.get("pass") == total:
            return f"all {total} fixture{'s' if total != 1 else ''} pass"
        return f"none of {total} fixtures failing"
    return ", ".join(parts)


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= NOTE_LIMIT else text[: NOTE_LIMIT - 1] + "…"


def _notes_for(fx: dict[str, Any]) -> list[str]:
    try:
        return [_clip(n) for n in fixture_notes(fx)]
    except (KeyError, TypeError):  # a hand-written or trimmed report without runs
        return []


def _checks_cell(fx: dict[str, Any]) -> str:
    checks = [
        c for run in fx.get("runs") or [] for v in run.get("verdicts") or [] for c in v.get("checks") or []
    ]
    if not checks:
        return NO_STATUS
    return f"{sum(1 for c in checks if c.get('passed'))}/{len(checks)}"


def _table(
    current: dict[str, Any], baseline: dict[str, Any] | None, *, allow_removed: bool
) -> tuple[list[str], list[str]]:
    """The per-fixture table and the notes about fixtures whose definition changed."""
    cur = by_id(current)
    cur_repeat = int(current.get("repeat", 1))
    notes: list[str] = []
    if baseline is None:
        lines = ["| Fixture | Status | Checks |", "|---|---|---|"]
        for fid in sorted(cur):
            lines.append(f"| {fid} | {_status_cell(cur[fid], cur_repeat)} | {_checks_cell(cur[fid])} |")
        return lines, notes
    base = by_id(baseline)
    base_repeat = int(baseline.get("repeat", 1))
    with_intervals = min(base_repeat, cur_repeat) >= 2
    head = "| Fixture | Baseline | Current | Change |" + (" Δ pass rate (95%) |" if with_intervals else "")
    lines = [head, "|---|---|---|---|" + ("---|" if with_intervals else "")]
    for fid in sorted(set(base) | set(cur)):
        b, c = base.get(fid), cur.get(fid)
        label = change_label(
            b["status"] if b else None, c["status"] if c else None, allow_removed=allow_removed
        )
        if "regression" in label:
            label = f"**{label}**"
        row = f"| {fid} | {_status_cell(b, base_repeat)} | {_status_cell(c, cur_repeat)} | {label} |"
        if with_intervals:
            row += f" {diff_cell(b, c) if b and c else 'n/a'} |"
        lines.append(row)
        if b and c:
            note = fixture_change_note(
                fid, b, c, regraded=bool(baseline.get("regraded_from") or current.get("regraded_from"))
            )
            if note:
                notes.append(note)
    if with_intervals and min(base_repeat, cur_repeat) < FEW_TRIALS:
        notes.append(
            f"intervals over {base_repeat} and {cur_repeat} attempts: "
            "too few trials for an interval to mean much"
        )
    return lines, notes


def build_comment(
    current: dict[str, Any],
    baseline: dict[str, Any] | None = None,
    *,
    strict: bool = False,
    link: str | None = None,
    conflicts: list[str] | None = None,
    marker: str = MARKER,
    pass_k_gate: dict[str, Any] | None = None,
    changes: dict[str, Any] | None = None,
    allow_removed: bool = False,
) -> tuple[str, list[str]]:
    """The PR comment for `current` (against `baseline` when given) and the regressed fixture ids.

    `conflicts` are identity differences (`identity_conflicts`) to warn about;
    `link` is where the full report lives (the workflow run, an artifact); `strict`
    counts `partial` as failing, like `run --strict`.
    """
    summary = {k: int(v) for k, v in dict(current.get("summary") or {}).items()}
    if "total" not in summary:
        statuses = [fx["status"] for fx in current["fixtures"]]
        summary = {s: statuses.count(s) for s in ("pass", "blocked", "partial", "fail", "error")}
        summary["total"] = len(statuses)
    failing = sorted(fx["id"] for fx in current["fixtures"] if is_failing(fx["status"], strict))
    regressions = (
        regressed_fixtures(baseline, current, allow_removed=allow_removed) if baseline is not None else None
    )
    verdict = _verdict(summary, failing, regressions)
    if pass_k_gate is not None:
        gate_rows = pass_k_gate["fixtures"]
        regressions = sorted(
            set(regressions or []) | {row["id"] for row in gate_rows if row["verdict"] == "regression"}
        )
        verdict = _verdict(summary, failing, regressions)
        if any(row["verdict"] == "incomparable" for row in gate_rows):
            verdict = "pass-k comparison incomplete · " + verdict
    if changes and any(r["verdict"] == "regression" for r in changes.values()):
        verdict = "performance regression · " + verdict.replace("no regression", "no fixture regression")
    lines = [marker, f"### agent-eval: {verdict}", ""]
    lines += [f"**{summary_line(summary)}**" + (" (strict: partial counts as failing)" if strict else "")]
    lines += ["", _header_line(current), ""]
    if changes:
        lines += [*usage.comparison_lines(changes), ""]
    if conflicts:
        lines += [
            "> **Identity mismatch:** the baseline comes from a different agent ("
            + "; ".join(conflicts)
            + ")",
            "",
        ]
    if regressions:
        lines += ["Regressions: " + ", ".join(f"`{fid}`" for fid in regressions), ""]
    table, notes = _table(current, baseline, allow_removed=allow_removed)
    if len(current["fixtures"]) > DETAILS_ABOVE:
        lines += [
            "<details>",
            f"<summary>Per-fixture statuses ({len(current['fixtures'])} fixtures)</summary>",
            "",
            *table,
            "",
            "</details>",
            "",
        ]
    else:
        lines += [*table, ""]
    if pass_k_gate is not None:
        lines += [*pass_k_lines(pass_k_gate), ""]
    not_passing = [
        fx for fx in sorted(current["fixtures"], key=lambda f: str(f["id"])) if fx["status"] != "pass"
    ]
    if not_passing:
        lines += ["**Failing checks**", ""]
        for fx in not_passing:
            detail = "; ".join(_notes_for(fx)) or "no detail recorded"
            lines.append(f"- `{fx['id']}` ({fx['status']}): {detail}")
        lines.append("")
    if notes:
        lines += [f"- {note}" for note in notes] + [""]
    footer = f"agent-eval-skeleton {__version__}"
    if link:
        footer = f"Full report and transcripts: {link} · " + footer
    lines.append(f"<sub>{footer}</sub>")
    return "\n".join(lines) + "\n", regressions or []
