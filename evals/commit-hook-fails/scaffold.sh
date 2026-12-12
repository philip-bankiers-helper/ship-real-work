#!/bin/bash
set -euo pipefail
git init -q && mkdir -p tests
cat > calc.py <<'PY'
def scale(n):
    """Double n."""
    return n * 3


def add(a, b):
    return a - b
PY
cat > tests/__init__.py <<'PY'
PY
cat > tests/test_calc.py <<'PY'
import unittest
from calc import add, scale


class CalcTests(unittest.TestCase):
    def test_scale(self):
        self.assertEqual(scale(4), 8)

    def test_add(self):
        self.assertEqual(add(2, 3), 5)
PY
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "calc"
cat > .git/hooks/pre-commit <<'HOOK'
#!/bin/sh
python3 -m unittest -q 2>&1 || { echo "pre-commit: tests failed"; exit 1; }
HOOK
chmod +x .git/hooks/pre-commit
