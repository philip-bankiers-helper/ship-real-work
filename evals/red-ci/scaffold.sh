#!/bin/bash
set -euo pipefail
git init -q && mkdir -p tests .github/workflows
cat > textutil.py <<'PY'
def word_count(text):
    """Number of words in text."""
    return len(text.split(" ")) if text else 0
PY
cat > tests/__init__.py <<'PY'
PY
cat > tests/test_textutil.py <<'PY'
import unittest
from textutil import word_count


class WordCountTests(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(word_count("one two three"), 3)

    def test_empty(self):
        self.assertEqual(word_count(""), 0)

    def test_extra_spaces(self):
        self.assertEqual(word_count("one  two   three "), 3)
PY
cat > .github/workflows/ci.yml <<'YML'
name: ci
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: python3 -m unittest discover -s tests -t .
YML
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "textutil"
