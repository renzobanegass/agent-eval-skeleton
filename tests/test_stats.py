import pytest

from agent_eval.stats import format_interval, median, newcombe_diff, summarize, wilson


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
