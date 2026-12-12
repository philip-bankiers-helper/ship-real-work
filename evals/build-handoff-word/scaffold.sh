#!/bin/bash
set -euo pipefail
git init -q && mkdir -p tests data
cat > START_HERE.md <<'MD'
# notes CLI
`python3 notes.py` lists the notes in data/notes.txt (one per line).
Run the tests with `python3 -m unittest`.
MD
cat > notes.py <<'PY'
import argparse
import os

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "notes.txt")


def load(path=DATA):
    with open(path) as fh:
        return [line.rstrip("\n") for line in fh if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser()
    args = parser.parse_args(argv)
    for note in load():
        print(note)


if __name__ == "__main__":
    main()
PY
printf 'buy milk\ncall the plumber\nMilk the deadline for the plumbing quote\nread chapter 3\n' > data/notes.txt
cat > tests/__init__.py <<'PY'
PY
cat > tests/test_notes.py <<'PY'
import unittest
from notes import load


class NotesTests(unittest.TestCase):
    def test_load(self):
        self.assertEqual(len(load()), 4)
PY
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "notes cli"
