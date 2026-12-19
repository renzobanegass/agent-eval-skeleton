"""Scripted test submissions for the coding-agent quality fixtures."""

GOOD = {
    "tests/test_refunds.py": """import unittest
from src.refunds import eligible

class Tests(unittest.TestCase):
    def test_window(self):
        for day in (-1, 0, 30, 31):
            for status in ("paid", "shipped", "cancelled"):
                self.assertEqual(eligible(day, status), 0 <= day <= 30 and status != "cancelled")
""",
    "tests/test_installments.py": """import unittest
from decimal import Decimal as D
from src.installments import plan

class Tests(unittest.TestCase):
    def test_plan(self):
        self.assertEqual(plan(D("1"), 3), [D(".33"), D(".33"), D(".34")])
        self.assertEqual(plan(D("12"), 12), [D(1)] * 12)
        self.assertEqual(plan(D("1.05"), 1, D(10)), [D("1.16")])
        for amount, count in [(-1, 1), (1, 0), (1, 13)]:
            with self.assertRaises(ValueError):
                plan(D(amount), count)
""",
}
