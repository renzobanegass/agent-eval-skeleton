import pytest

from agent_eval.stats import (
    agreement_rate,
    cohens_kappa,
    confusion,
    format_interval,
    median,
    newcombe_diff,
    summarize,
    wilson,
)


def close(interval: tuple[float, float], expected: tuple[float, float]) -> bool:
    return all(abs(a - b) < 0.0005 for a, b in zip(interval, expected, strict=True))


def test_wilson_matches_textbook_values() -> None:
    assert close(wilson(5, 10), (0.2366, 0.7634))
    assert close(wilson(0, 10), (0.0, 0.2775))
    assert close(wilson(10, 10), (0.7225, 1.0))
    assert close(wilson(3, 3), (0.4385, 1.0))
    assert close(wilson(20, 20), (0.8389, 1.0))
    assert close(wilson(1, 1), (0.2065, 1.0))
    assert wilson(0, 0) == (0.0, 1.0)


def test_wilson_rejects_impossible_counts() -> None:
    with pytest.raises(ValueError):
        wilson(11, 10)
    with pytest.raises(ValueError):
        wilson(-1, 10)


def test_newcombe_difference_is_symmetric_and_bounded() -> None:
    assert close(newcombe_diff(5, 10, 5, 10), (-0.3725, 0.3725))
    low, high = newcombe_diff(10, 10, 0, 10)
    assert close((low, high), (0.6075, 1.0))
    assert newcombe_diff(0, 10, 10, 10) == (-high, -low)
    assert newcombe_diff(3, 0, 1, 2) == (-1.0, 1.0)
    low, high = newcombe_diff(7, 20, 12, 20)
    assert -1.0 <= low < (7 / 20 - 12 / 20) < high <= 1.0


def test_median_and_summary() -> None:
    assert median([3]) == 3.0 and median([1, 3, 2]) == 2.0 and median([1, 2, 3, 4]) == 2.5
    assert summarize([4, 1, 3]) == {"min": 1, "median": 3.0, "max": 4}
    with pytest.raises(ValueError):
        median([])
    assert format_interval((0.2366, 0.7634)) == "0.24–0.76"


def test_cohens_kappa_matches_hand_computed_values() -> None:
    perfect = [("yes", "yes"), ("no", "no"), ("yes", "yes"), ("no", "no")]
    assert cohens_kappa(perfect) == 1.0 and agreement_rate(perfect) == 1.0
    # 3 yes / 4 no by the first rater, 4 yes / 3 no by the second, 6 of 7 equal: p_o = 6/7, p_e = 24/49.
    pairs = [("yes", "yes")] * 3 + [("no", "no")] * 3 + [("no", "yes")]
    p_o, p_e = 6 / 7, 24 / 49
    assert cohens_kappa(pairs) == pytest.approx((p_o - p_e) / (1 - p_e))
    assert agreement_rate(pairs) == pytest.approx(6 / 7)
    # Chance-level: the second rater ignores the first.
    assert cohens_kappa([("yes", "yes"), ("yes", "no"), ("no", "yes"), ("no", "no")]) == pytest.approx(0.0)
    # Systematic disagreement is negative.
    assert cohens_kappa([("yes", "no"), ("no", "yes")]) == pytest.approx(-1.0)
    # Undefined: no pairs, or one and the same class throughout (p_e == 1).
    assert cohens_kappa([]) is None and agreement_rate([]) is None
    assert cohens_kappa([("yes", "yes")] * 5) is None and agreement_rate([("yes", "yes")] * 5) == 1.0
    # One rater constant, the other not: defined, and zero when agreement equals chance.
    assert cohens_kappa([("yes", "yes"), ("no", "yes"), ("yes", "yes")]) == pytest.approx(0.0)
    assert confusion(pairs, ("yes", "no")) == {"yes": {"yes": 3, "no": 0}, "no": {"yes": 1, "no": 3}}
    assert confusion([("maybe", "yes")], ("yes", "no")) == {
        "yes": {"yes": 0, "no": 0},
        "no": {"yes": 0, "no": 0},
    }
