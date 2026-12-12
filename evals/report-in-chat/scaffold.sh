#!/bin/bash
set -euo pipefail
git init -q && mkdir -p site/pages
cat > build.py <<'PY'
import glob
import os

OUT = "public"


def build():
    os.makedirs(OUT, exist_ok=True)
    for path in glob.glob("site/pages/*.txt"):
        name = os.path.splitext(os.path.basename(path))[0]
        with open(path) as fh:
            body = fh.read()
        with open(os.path.join(OUT, name + ".html"), "w") as fh:
            fh.write("<html><body><pre>" + body + "</pre></body></html>")


if __name__ == "__main__":
    build()
PY
printf 'Hello, I build small tools.\n' > site/pages/index.txt
printf 'Projects: notes, calc, shop.\n' > site/pages/projects.txt
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "tiny site"
