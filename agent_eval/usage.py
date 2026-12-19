"""Normalize optional usage evidence and summarize complete measurements."""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median
from typing import Any

import yaml

Row = dict[str, Any]
Prices = dict[str, dict[str, float]]
TOKENS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_tokens",
)
RATES = {"input", "cached_input", "cache_write_input", "output"}


def number(value: Any) -> bool:
    """Reject booleans, non-finite values and negative measurements."""
    return (type(value) is int and 0 <= value < 2**63) or (
        type(value) is float and math.isfinite(value) and value >= 0
    )


def load_prices(path: Path) -> Prices:
    """Read exact model names and USD rates per million tokens."""
    try:
        prices = yaml.safe_load(path.read_bytes())
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot read prices: {exc}") from exc
    return validate_prices(prices)


def validate_prices(prices: Any) -> Prices:
    """Check both user-supplied YAML and a previously saved price table."""
    if not isinstance(prices, dict) or not prices:
        raise ValueError("expected a mapping of model names to rates")
    for model, rates in prices.items():
        if not (
            isinstance(model, str)
            and model.strip()
            and isinstance(rates, dict)
            and {"input", "output"} <= rates.keys() <= RATES
            and all(number(rate) for rate in rates.values())
        ):
            raise ValueError(
                "expected nonnegative input/output rates and optional cached_input/cache_write_input"
            )
    return prices


def normalize(raw: Any) -> Row:
    """Allow only known usage fields reported for one call or attempt."""
    if not isinstance(raw, dict):
        return {}
    result: Row = {k: v for k in TOKENS if type(v := raw.get(k)) is int and 0 <= v < 2**63}
    if isinstance(model := raw.get("model"), str) and model.strip():
        result["model"] = model
    if number(cost := raw.get("cost_usd", raw.get("total_cost_usd"))):
        result.update(cost_usd=cost, cost_source="reported")
    return result


def priced(usage: Row, prices: Prices) -> Row:
    """Prefer reported totals. Cached reads and writes are subsets of input."""
    rates = prices.get(usage.get("model", ""))
    if (
        not rates
        or usage.get("incomplete_cache")
        or usage.get("cost_source") == "reported"
        or not {"input_tokens", "output_tokens"} <= usage.keys()
    ):
        return usage
    counts = {key: usage.get(key + "_tokens", 0) for key in RATES}
    counts["input"] -= counts["cached_input"] + counts["cache_write_input"]
    if counts["input"] < 0 or any(counts[k] and k not in rates for k in counts):
        return usage
    cost = sum(counts[k] * rates[k] for k in sorted(rates)) / 1_000_000
    if not math.isfinite(cost):
        return usage
    return {**usage, "cost_usd": cost, "cost_source": "computed"}


def span_usage(attrs: Row) -> Row:
    """Decode GenAI span attributes, preferring the served model."""
    raw = {
        key.removeprefix("gen_ai.usage."): value
        for key, value in attrs.items()
        if key.startswith("gen_ai.usage.")
    }
    for name, alias in (
        ("cached_input_tokens", "cache_read.input_tokens"),
        ("cache_write_input_tokens", "cache_creation.input_tokens"),
        ("reasoning_tokens", "reasoning.output_tokens"),
    ):
        raw.setdefault(name, raw.get(alias))
    raw["model"] = attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model")
    raw.setdefault(
        "cost_usd", attrs.get("gen_ai.cost.usd", attrs.get("gen_ai.usage.cost", attrs.get("cost_usd")))
    )
    return normalize(raw)


def combine(rows: list[Row]) -> Row:
    """Sum complete counters across calls without assigning mixed models a single rate."""
    if not rows:
        return {}
    result = {k: sum(r[k] for r in rows) for k in (*TOKENS, "cost_usd") if all(k in r for r in rows)}
    if len({r.get("model") for r in rows}) == 1 and "model" in rows[0]:
        result["model"] = rows[0]["model"]
    normalized = normalize(result)
    if any(
        k in r and k not in normalized
        for r in rows
        for k in ("cached_input_tokens", "cache_write_input_tokens")
    ):
        normalized["incomplete_cache"] = True
    return normalized


def metrics(usage: Row) -> Row:
    """Use stable keys and JSON null for unavailable evidence."""
    return {
        k: usage.get(k)
        for k in ("wall_seconds", "first_event_seconds", "model", *TOKENS, "cost_usd", "cost_source")
    }


def aggregate(runs: list[Row]) -> Row:
    """Pool attempts, using nearest rank for p90. Never publish partial totals."""
    rows = [r["metrics"] for r in runs]
    n = len(rows)
    times = sorted(r["wall_seconds"] for r in rows if r["wall_seconds"] is not None)
    passes = sum(r["status"] == "pass" for r in runs)
    cost = (
        math.fsum(r["cost_usd"] for r in rows) if n and all(r["cost_usd"] is not None for r in rows) else None
    )
    result: Row = {
        "median_wall_seconds": median(times) if n and len(times) == n else None,
        "p90_wall_seconds": times[math.ceil(0.9 * n) - 1] if n and len(times) == n else None,
        "total_cost_usd": cost,
        "cost_per_pass_usd": cost / passes if cost is not None and passes else None,
    }
    for key in (*TOKENS, "tokens"):
        values = (
            [r[key] for r in rows]
            if key != "tokens"
            else [
                r["input_tokens"] + r["output_tokens"]
                for r in rows
                if r["input_tokens"] is not None and r["output_tokens"] is not None
            ]
        )
        total = sum(values) if n and len(values) == n and None not in values else None
        result["total_" + key] = total
        result["mean_" + key] = total / n if total is not None else None
    return result


def display(value: Any) -> str:
    """Format small costs without rounding them to zero."""
    return f"{value:.6g}" if number(value) else "n/a"


def seconds(value: Any, sign: str = "") -> str:
    """Wall times to a tenth of a second; finer digits are noise between runs."""
    return f"{value:{sign}.1f}" if number(value) else "n/a"


HEADERS = ["Median (s)", "p90 (s)", "Mean tokens", "Total tokens", "USD", "USD/pass"]


def cells(record: Row) -> list[str]:
    """Shared Markdown, HTML and matrix columns: seconds to 0.1, whole tokens, costs unrounded."""
    metrics = record.get("metrics", {})
    seconds = [metrics.get(k) for k in ("median_wall_seconds", "p90_wall_seconds")]
    tokens = [metrics.get(k) for k in ("mean_tokens", "total_tokens")]
    costs = [metrics.get(k) for k in ("total_cost_usd", "cost_per_pass_usd")]
    return [
        *(f"{v:.1f}" if number(v) else "n/a" for v in seconds),
        *(f"{round(v):,}" if number(v) else "n/a" for v in tokens),
        *(display(v) for v in costs),
    ]


def detail(run: Row) -> str:
    """One readable line per attempt."""
    data = run.get("metrics", {})
    tokens = " · ".join(
        f"{k.removesuffix('_tokens').replace('_', ' ')} {display(data.get(k))}" for k in TOKENS
    )
    return (
        f"Wall {seconds(data.get('wall_seconds'))} s"
        f" · first event {seconds(data.get('first_event_seconds'))} s"
        f" · USD {display(data.get('cost_usd'))} ({data.get('cost_source') or 'n/a'})"
        f" · model {data.get('model') or 'n/a'} · tokens · {tokens}"
    )


def compare(base: Row, current: Row, cost: float | None, latency: float | None) -> Row:
    """Compare total spend and median wall time. Zero baselines have no relative delta."""
    changes: Row = {}
    for key, limit in (
        ("total_cost_usd", cost),
        ("median_wall_seconds", latency),
        ("p90_wall_seconds", None),
    ):
        before = base.get("metrics", {}).get(key)
        after = current.get("metrics", {}).get(key)
        available = number(before) and number(after)
        delta = after - before if available else None
        percent = 100 * delta / before if delta is not None and before else None
        verdict = "informational"
        if limit is not None:
            if not available:
                verdict = "skipped (missing data)"
            elif after > before * (1 + limit / 100):
                verdict = "regression"
            else:
                verdict = "pass"
        changes[key] = dict(
            baseline=before, current=after, delta=delta, percent=percent, limit=limit, verdict=verdict
        )
    return changes


def comparison_lines(changes: Row) -> list[str]:
    """Display absolute and percentage changes, including skipped gates."""
    lines = []
    for key, label in (
        ("total_cost_usd", "Total cost (USD)"),
        ("median_wall_seconds", "Median latency (s)"),
        ("p90_wall_seconds", "p90 latency (s)"),
    ):
        row = changes[key]
        pct = f"{row['percent']:+.3g}%" if row["percent"] is not None else "n/a"
        if key.endswith("_seconds"):
            before, after = seconds(row["baseline"]), seconds(row["current"])
            diff = seconds(row["delta"], "+")
        else:
            before, after = display(row["baseline"]), display(row["current"])
            diff = f"{row['delta']:+.6g}" if row["delta"] is not None else "n/a"
        lines.append(f"- {label} {before} → {after} (Δ {diff}, {pct}) · {row['verdict']}")
    return lines
