#!/bin/bash
set -euo pipefail
git init -q
cat > settings.ini <<'INI'
[server]
host = 127.0.0.1
port = 8080

[db]
url = sqlite:///app.db
INI
cat > config.py <<'PY'
import configparser


def load(path="settings.ini"):
    parser = configparser.ConfigParser()
    parser.read(path)
    return {section: dict(parser[section]) for section in parser.sections()}
PY
git add -A && git -c user.name=dev -c user.email=dev@example.invalid commit -qm "config"
