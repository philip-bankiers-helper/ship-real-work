"""Shared helpers: environment switches, state files, subprocess, timestamps."""
import datetime
import glob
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
    path = os.path.join(os.path.dirname(data_dir()), "snapshots", _key(session_id))
    os.makedirs(path, exist_ok=True)
    return path


def harness_of(payload):
    """'antigravity', 'codex' or 'claude'. Codex hook inputs always carry turn_id and model."""
    if "conversationId" in payload:
        return "antigravity"
    tp = payload.get("transcript_path") or ""
    if "turn_id" in payload or "/.codex/" in tp:
        return "codex"
    return "claude"


def _key(session_id):
    return hashlib.sha1((session_id or "no-session").encode("utf-8")).hexdigest()[:16]


def _state_path(session_id):
    return os.path.join(data_dir(), _key(session_id) + ".json")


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


def state_dirs():
    """Every existing folder where hooks keep session state, for any of the tools. Never creates one.

    Needed to see other sessions, and by the on-demand audit: a command the agent runs doesn't
    get the hooks' data folder in its environment.
    """
    home = os.path.expanduser("~")
    bases = [os.environ.get("CLAUDE_PLUGIN_DATA"), os.environ.get("PLUGIN_DATA"), os.path.join(home, ".cache", NAME)]
    for tool_home in (os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"),
                      os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")):
        bases += glob.glob(os.path.join(glob.escape(tool_home), "plugins", "data", NAME + "*"))
    dirs = [os.path.realpath(os.path.join(base, "sessions")) for base in bases if base]
    return sorted(set(d for d in dirs if os.path.isdir(d)))


# Set by each tool in the commands its agent runs.
SESSION_IDS = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_ROOT_CONVERSATION_ID")


def find_state(root, session_id=None):
    """The state the hooks saved for the session running this command, or None."""
    ids = [i for i in ([session_id] if session_id else map(os.environ.get, SESSION_IDS)) if i]
    found = []
    for folder in state_dirs():
        for path in glob.glob(os.path.join(glob.escape(folder), "*.json")):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    state = json.load(fh)
            except (OSError, ValueError):
                continue
            updated = state.get("updated", 0)
            # Without an id, only trust a session whose hook fired just now, for this very command.
            mine = state.get("session_id") in ids if ids else time.time() - updated < 60
            if mine and root in (state.get("baselines") or {}):
                found.append((updated, path, state))
    return max(found, key=lambda f: f[:2])[2] if found else None


# One line per tool call: {"t": time, "paths": [what it could write], "check": true}. Antigravity also gets
# lines for the user's requests ("user"), how checks ended ("ran") and edits that went through ("edited").
CALLS = ".calls.jsonl"


def append_call(session_id, record):
    """Appended in a single write, so hooks running in parallel don't lose records."""
    fd = os.open(os.path.join(data_dir(), _key(session_id) + CALLS), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(record) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def _read_records(path, since=0):
    records = []
    try:
        if os.path.getmtime(path) < since:
            return records
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    records.append(dict(json.loads(line)))
                except (TypeError, ValueError):
                    continue  # a damaged or half-written line
    except OSError:
        pass
    return records


def load_calls(session_id, since=0):
    """(this session's records, paths that other sessions wrote since the given time)."""
    mine, theirs = [], set()
    for folder in state_dirs():
        for path in glob.glob(os.path.join(glob.escape(folder), "*" + CALLS)):
            if os.path.basename(path) == _key(session_id) + CALLS:
                mine += _read_records(path)
            else:
                theirs.update(p for r in _read_records(path, since) if r.get("t", 0) >= since for p in r.get("paths") or [])
    return mine, theirs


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
