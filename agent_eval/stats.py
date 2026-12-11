"""Interval arithmetic for repeated runs and rater agreement. Pure functions, no numpy.

`wilson` is the score interval for one pass rate; `newcombe_diff` is Newcombe's
hybrid score interval for the difference between two pass rates; `cohens_kappa`
is the agreement between two raters that `agent-eval calibrate` prints. All are
the textbook formulas; none claims anything about significance.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from fractions import Fraction

Z_95 = 1.96
FEW_TRIALS = 6  # below this many attempts, an interval is printed with a warning


def pass_at_k(passes: int, attempts: int, k: int) -> Fraction:
    """Probability that all k attempts drawn without replacement passed."""
    if not 0 <= passes <= attempts or not 1 <= k <= attempts:
        raise ValueError(f"invalid counts for pass^{k}: {passes}/{attempts}")
    return Fraction(math.comb(passes, k), math.comb(attempts, k))


def wilson(passes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson score interval for `passes` successes out of `n` trials; (0.0, 1.0) when n == 0."""
    if n <= 0:
        return (0.0, 1.0)
    if not 0 <= passes <= n:
        raise ValueError(f"passes must be between 0 and n, got {passes}/{n}")
    p = passes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return (max(0.0, centre - half), min(1.0, centre + half))


def newcombe_diff(p1: int, n1: int, p2: int, n2: int, z: float = Z_95) -> tuple[float, float]:
    """Newcombe hybrid score interval for (p1/n1) - (p2/n2); (-1.0, 1.0) when either n is 0.

    `p1`/`p2` are pass counts, `n1`/`n2` trial counts, matching `wilson`.
    """
    if n1 <= 0 or n2 <= 0:
        return (-1.0, 1.0)
    rate1, rate2 = p1 / n1, p2 / n2
    low1, high1 = wilson(p1, n1, z)
    low2, high2 = wilson(p2, n2, z)
    diff = rate1 - rate2
    low = diff - math.sqrt((rate1 - low1) ** 2 + (high2 - rate2) ** 2)
    high = diff + math.sqrt((high1 - rate1) ** 2 + (rate2 - low2) ** 2)
    return (max(-1.0, low), min(1.0, high))


def median(values: Sequence[int]) -> float:
    """Median of a non-empty sequence of integers (the mean of the middle two when even)."""
    if not values:
        raise ValueError("median of an empty sequence")
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2


def summarize(values: Sequence[int]) -> dict[str, float | int]:
    """{min, median, max} of a non-empty sequence."""
    return {"min": min(values), "median": median(values), "max": max(values)}


def format_interval(interval: tuple[float, float]) -> str:
    """`low–high` with two decimals, as the reports print intervals."""
    return f"{interval[0]:.2f}–{interval[1]:.2f}"


def agreement_rate(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Fraction of label pairs whose two labels are equal; None when there are no pairs."""
    if not pairs:
        return None
    return sum(1 for a, b in pairs if a == b) / len(pairs)


def cohens_kappa(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Cohen's kappa between two raters over paired labels; None when it is undefined.

    kappa = (p_o - p_e) / (1 - p_e), with p_o the observed agreement and p_e the
    agreement expected from each rater's label frequencies. It is undefined
    (None) with no pairs and when p_e is 1, which happens when both raters used
    one and the same class for every item: there is nothing to agree beyond
    chance about, so the report prints "n/a" rather than 1.0.
    """
    if not pairs:
        return None
    n = len(pairs)
    labels = sorted({label for pair in pairs for label in pair})
    first = {label: sum(1 for a, _ in pairs if a == label) for label in labels}
    second = {label: sum(1 for _, b in pairs if b == label) for label in labels}
    observed = sum(1 for a, b in pairs if a == b) / n
    expected = sum(first[label] * second[label] for label in labels) / (n * n)
    if math.isclose(expected, 1.0):
        return None
    return (observed - expected) / (1 - expected)


def confusion(pairs: Sequence[tuple[str, str]], labels: Sequence[str]) -> dict[str, dict[str, int]]:
    """`counts[first][second]` over `labels`, with every cell present (zero when unseen)."""
    counts = {a: dict.fromkeys(labels, 0) for a in labels}
    for a, b in pairs:
        if a in counts and b in counts[a]:
            counts[a][b] += 1
    return counts
