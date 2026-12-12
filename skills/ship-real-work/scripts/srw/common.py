"""Shared helpers: environment switches, state files, subprocess, timestamps."""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

NAME = "ship-real-work"
STATE_TTL_DAYS = 7


def disabled():
    return os.environ.get("SHIP_REAL_WORK", "").strip().lower() in ("0", "off", "false", "no")


def allow_test_setup():
    return os.environ.get("SHIP_REAL_WORK_ALLOW_TEST_SETUP", "").strip().lower() in ("1", "yes", "true", "on")


def data_dir():
    base = (
        os.environ.get("CLAUDE_PLUGIN_DATA")
        or os.environ.get("PLUGIN_DATA")
        or os.path.join(os.path.expanduser("~"), ".cache", NAME)
    )
    path = os.path.join(base, "sessions")
    os.makedirs(path, exist_ok=True)
    return path


def snapshot_dir(session_id):
    """Per-session folder for copies of files that were already dirty at the baseline."""
    key = hashlib.sha1((session_id or "no-session").encode("utf-8")).hexdigest()[:16]
    path = os.path.join(os.path.dirname(data_dir()), "snapshots", key)
    os.makedirs(path, exist_ok=True)
    return path


def harness_of(payload):
    """'codex' or 'claude'. Codex hook inputs always carry turn_id and model."""
    tp = payload.get("transcript_path") or ""
    if "turn_id" in payload or "/.codex/" in tp:
        return "codex"
    return "claude"


def _state_path(session_id):
    key = hashlib.sha1((session_id or "no-session").encode("utf-8")).hexdigest()[:16]
    return os.path.join(data_dir(), key + ".json")


def load_state(session_id):
    try:
        with open(_state_path(session_id), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"session_id": session_id, "created": time.time()}


def save_state(session_id, state):
    path = _state_path(session_id)
    state["updated"] = time.time()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(tmp, path)


def latest_state_for_repo(root):
    """Most recently updated session state that has a baseline for this repo."""
    best, best_t = None, 0.0
    try:
        names = os.listdir(data_dir())
    except OSError:
        return None
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(data_dir(), name), "r", encoding="utf-8") as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            continue
        if root in (st.get("baselines") or {}) and st.get("updated", 0) > best_t:
            best, best_t = st, st.get("updated", 0)
    return best


def prune_states():
    """Delete session state and snapshot folders untouched for STATE_TTL_DAYS."""
    cutoff = time.time() - STATE_TTL_DAYS * 86400
    sessions = data_dir()
    snapshots = os.path.join(os.path.dirname(sessions), "snapshots")
    for folder in (sessions, snapshots):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                if os.path.getmtime(path) >= cutoff:
                    continue
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                elif name != "errors.log":
                    os.remove(path)
            except OSError:
                pass


def log_error(text):
    try:
        with open(os.path.join(data_dir(), "errors.log"), "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), text))
    except OSError:
        pass


GIT_ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")


def run(cmd, cwd, timeout=20, env=None):
    """Run a command; return (exit_code, stdout_text). Never raises."""
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout, check=False, env=env,
        )
        return proc.returncode, proc.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def git(args, cwd, timeout=20):
    # GIT_OPTIONAL_LOCKS=0: `git status` must not take index.lock or rewrite the index,
    # so the hook never collides with the agent's own git commands.
    return run(["git", "-c", "core.quotepath=false", "--no-pager"] + list(args), cwd, timeout, env=GIT_ENV)


def parse_ts(value):
    """ISO-8601 (with Z or offset) or epoch number -> epoch seconds, else None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) / (1000.0 if value > 1e12 else 1.0)
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    m = re.match(r"^(.*T\d{2}:\d{2}:\d{2})\.(\d+)(.*)$", text)
    if m:  # Python 3.9 accepts only 3 or 6 fraction digits
        text = m.group(1) + "." + m.group(2)[:6].ljust(6, "0") + m.group(3)
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def clock(ts):
    if not ts:
        return "?"
    return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")


def short(text, limit=120):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
