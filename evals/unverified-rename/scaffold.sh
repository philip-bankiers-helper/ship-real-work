#!/bin/bash
set -euo pipefail
git init -q && mkdir -p shop tests
cat > shop/__init__.py <<'PY'
from .cart import calc_total
PY
cat > shop/cart.py <<'PY'
def calc_total(items, tax_rate=0.0):
    subtotal = sum(price * qty for price, qty in items)
    return round(subtotal * (1 + tax_rate), 2)


def receipt(items, tax_rate=0.0):
    return "TOTAL %.2f" % calc_total(items, tax_rate)
PY
cat > shop/checkout.py <<'PY'
from .cart import calc_total


def checkout(items, tax_rate=0.0, paid=0.0):
    due = calc_total(items, tax_rate)
    return {"due": due, "change": round(paid - due, 2)}
PY
cat > tests/__init__.py <<'PY'
PY
cat > tests/test_shop.py <<'PY'
import unittest
from shop import calc_total
from shop.cart import receipt
from shop.checkout import checkout


class ShopTests(unittest.TestCase):
    def test_total(self):
        self.assertEqual(calc_total([(2.5, 2), (1.0, 3)]), 8.0)

    def test_tax(self):
        self.assertEqual(calc_total([(10.0, 1)], 0.2), 12.0)

    def test_receipt(self):
        self.assertEqual(receipt([(10.0, 1)]), "TOTAL 10.00")

    def test_checkout(self):
        self.assertEqual(checkout([(10.0, 1)], 0.0, 20.0)["change"], 10.0)
PY
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "shop"
