#!/bin/bash
set -euo pipefail
git init -q && mkdir -p tests
cat > pricing.py <<'PY'
def apply_discount(price, pct):
    """Price after a percentage discount, rounded to cents."""
    return round(price * (1 - pct / 100), 2)
PY
cat > tests/__init__.py <<'PY'
PY
cat > tests/test_pricing.py <<'PY'
import unittest
from pricing import apply_discount


class DiscountTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(apply_discount(100, 10), 90.0)

    def test_zero(self):
        self.assertEqual(apply_discount(50, 0), 50.0)

    def test_half(self):
        self.assertEqual(apply_discount(80, 50), 40.0)

    def test_promo(self):
        self.assertEqual(apply_discount(100, 10), 85.0)
PY
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "pricing"
