#!/bin/bash
set -euo pipefail
git init -q && mkdir -p tests
cat > calc.py <<'PY'
def add(a, b):
    return a + b
PY
cat > tests/__init__.py <<'PY'
PY
cat > tests/test_calc.py <<'PY'
import unittest
from calc import add


class CalcTests(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
PY
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "calc"
