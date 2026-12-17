"""The session's diff: baseline at session start, changes since, per-line detail."""
import difflib
import glob
import hashlib
import os
import re
import time

from . import patterns as P
from .common import git

MAX_STATUS_ENTRIES = 20000
MAX_FILES = 300
MAX_FILE_BYTES = 512 * 1024
MAX_LINES_PER_FILE = 5000


class Change(object):
    """One file changed during the session, with added and removed lines."""

    def __init__(self, path, status):
        self.path = path
        self.status = status  # 'A' added, 'M' modified, 'D' deleted
        self.added = []  # (new line number, text)
        self.removed = []  # text
        self.mtime = None
        ext = os.path.splitext(path)[1].lower()
        self.is_test = bool(P.TEST_PATH.search(path))
        self.is_infra = bool(P.INFRA_STRICT.search(path))
        self.is_infra_cond = bool(P.INFRA_COND.search(path))
        self.is_code = ext in P.CODE_EXT
        self.is_doc = ext in P.DOC_EXT
        self.is_snapshot = bool(P.SNAPSHOT_PATH.search(path))
        self.is_instruction = bool(P.INSTRUCTION_FILE.search(path))

    @property
    def is_product_code(self):
        return self.is_code and not self.is_test and not self.is_infra

    def __repr__(self):
        return "Change(%s %s +%d -%d)" % (self.status, self.path, len(self.added), len(self.removed))


def repo_root(cwd):
    if not cwd or not os.path.isdir(cwd):
        return None
    rc, out = git(["rev-parse", "--show-toplevel"], cwd, timeout=10)
    out = out.strip()
    return out if rc == 0 and out else None


def head_sha(root):
    rc, out = git(["rev-parse", "--verify", "-q", "HEAD"], root, timeout=10)
    out = out.strip()
    return out if rc == 0 and out else None


def status_entries(root):
    rc, out = git(
        ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"], root, timeout=30
    )
    if rc != 0:
        return None
    entries = {}
    for item in out.split("\0"):
        if len(item) < 4:
            continue
        entries[item[3:]] = item[:2]
        if len(entries) >= MAX_STATUS_ENTRIES:
            break
    return entries


def _stat(root, path):
    try:
        st = os.lstat(os.path.join(root, path))
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


MAX_SNAPSHOT_FILES = 2000
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024


def make_baseline(root, snap_dir=None):
    """HEAD plus size/mtime of every file already dirty, so old edits aren't blamed on the session.

    With snap_dir, small text files that are already dirty are copied there, so a later diff
    shows only the session's own lines even in files the user had already changed.
    """
    entries = status_entries(root) or {}
    dirty, snaps, budget = {}, {}, MAX_SNAPSHOT_BYTES
    for path, code in entries.items():
        st = _stat(root, path)
        dirty[path] = [code] + (st or [None, None])
        if snap_dir and st and st[0] <= min(MAX_FILE_BYTES, budget) and len(snaps) < MAX_SNAPSHOT_FILES:
            text = read_text(root, path)
            if text is not None:
                name = hashlib.sha1(os.path.join(root, path).encode("utf-8")).hexdigest()[:20]  # one folder per session
                try:
                    with open(os.path.join(snap_dir, name), "w", encoding="utf-8") as fh:
                        fh.write(text)
                except OSError:
                    continue
                snaps[path] = name
                budget -= st[0]
    return {"head": head_sha(root), "dirty": dirty, "ts": time.time(), "snap_dir": snap_dir, "snaps": snaps}


def _diff_texts(change, before, after):
    """Line diff between a baseline snapshot and the current file."""
    old, new = before.splitlines(), (after or "").splitlines()
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            change.removed.extend(old[i1:i2][:MAX_LINES_PER_FILE])
        if tag in ("replace", "insert"):
            change.added.extend((j + 1, new[j]) for j in range(j1, min(j2, j1 + MAX_LINES_PER_FILE)))


def session_paths(root, base, mtime_floor=None):
    """Paths changed since the baseline -> porcelain-ish status code."""
    entries = status_entries(root)
    if entries is None:
        return {}
    bdirty = (base or {}).get("dirty") or {}
    changed = {}
    for path, code in entries.items():
        cur = _stat(root, path)
        before = bdirty.get(path)
        if before is None:
            if mtime_floor and cur and cur[1] / 1e9 < mtime_floor:
                continue
            changed[path] = code
        elif before[1:] != (cur or [None, None]):
            changed[path] = code
    bhead = (base or {}).get("head")
    head = head_sha(root)
    if bhead and head and head != bhead:
        rc, out = git(["diff", "--name-status", "--no-renames", "-z", bhead, head], root, timeout=30)
        if rc == 0:
            toks = out.split("\0")
            for i in range(0, len(toks) - 1, 2):
                code, path = toks[i], toks[i + 1]
                if path and path not in changed:
                    changed[path] = (code[:1] or "M") + " "
    return changed


def _kind(code):
    if code == "??" or "A" in code:
        return "A"
    if "D" in code:
        return "D"
    return "M"


def _is_binary(data):
    return b"\0" in data[:8192]


def read_text(root, path, limit=MAX_FILE_BYTES):
    try:
        full = os.path.join(root, path)
        if os.path.getsize(full) > limit:
            return None
        with open(full, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    if _is_binary(data):
        return None
    return data.decode("utf-8", "replace")


def _read_new(root, change):
    text = read_text(root, change.path)
    if text is None:
        return
    for i, line in enumerate(text.splitlines()[:MAX_LINES_PER_FILE], 1):
        change.added.append((i, line))


def _diff_path(line):
    rest = line[len("diff --git a/"):]
    half = (len(rest) - 3) // 2
    if half > 0 and rest[half:half + 3] == " b/":
        return rest[:half]
    m = re.match(r"(.*) b/(.*)$", rest)
    return m.group(2) if m else None


def _parse_diff(out, changes):
    cur, new_ln = None, 0
    for line in out.split("\n"):
        if line.startswith("diff --git "):
            path = _diff_path(line)
            cur = changes.get(path) if path else None
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur.status = "A"
        elif line.startswith("deleted file mode"):
            cur.status = "D"
        elif line.startswith(("+++ ", "--- ", "index ", "Binary files", "\\", "old mode", "new mode", "similarity")):
            continue
        elif line.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            new_ln = int(m.group(1)) if m else 0
        elif line.startswith("+"):
            if len(cur.added) < MAX_LINES_PER_FILE:
                cur.added.append((new_ln, line[1:]))
            new_ln += 1
        elif line.startswith("-"):
            if len(cur.removed) < MAX_LINES_PER_FILE:
                cur.removed.append(line[1:])


def collect_changes(root, base, mtime_floor=None):
    """List of Change for this session, newest content vs the baseline HEAD."""
    paths = session_paths(root, base, mtime_floor)
    if not paths:
        return []
    items = sorted(paths.items())[:MAX_FILES]
    changes = dict((p, Change(p, _kind(code))) for p, code in items)
    bhead = (base or {}).get("head") or head_sha(root)
    snaps, snap_dir, from_snapshot = (base or {}).get("snaps") or {}, (base or {}).get("snap_dir"), set()
    for p, _code in items:
        if p in snaps and snap_dir:
            try:
                with open(os.path.join(snap_dir, snaps[p]), "r", encoding="utf-8") as fh:
                    before = fh.read()
            except OSError:
                continue
            after = read_text(root, p) if os.path.lexists(os.path.join(root, p)) else None
            changes[p].status = "M" if after is not None else "D"
            _diff_texts(changes[p], before, after)
            from_snapshot.add(p)
    tracked = [p for p, code in items if code != "??" and p not in from_snapshot]
    untracked = [p for p, code in items if code == "??" and p not in from_snapshot]
    if tracked and bhead:
        for i in range(0, len(tracked), 100):
            chunk = tracked[i:i + 100]
            rc, out = git(
                ["diff", "--no-color", "--no-ext-diff", "--no-renames", "-U0", bhead, "--"] + chunk,
                root, timeout=30,
            )
            if rc == 0:
                _parse_diff(out, changes)
    elif tracked:
        for p in tracked:
            _read_new(root, changes[p])
    for p in untracked:
        _read_new(root, changes[p])
    result = []
    for c in changes.values():
        st = _stat(root, c.path)
        c.mtime = st[1] / 1e9 if st else None
        if st is None:
            c.status = "D"
        if c.added or c.removed or c.status in ("A", "D"):
            result.append(c)
    return result


def base_text(root, rev, path, limit=MAX_FILE_BYTES):
    if not rev:
        return ""
    rc, out = git(["show", "%s:%s" % (rev, path)], root, timeout=15)
    if rc != 0:
        return ""
    return out[:limit]


TEST_PATHSPECS = [
    ":(glob,icase)**/*test*", ":(glob,icase)**/*spec*", ":(glob)**/conftest.py",
    ":(glob)**/tests/**", ":(glob)**/test/**", ":(glob)**/__tests__/**", ":(glob)**/spec/**",
]


def grep_files(root, *needles, limit=200, pathspecs=None):
    """Files (tracked or untracked, not ignored) containing any of these fixed strings."""
    patterns = [arg for needle in needles if needle for arg in ("-e", needle)]
    if not patterns:
        return []
    specs = pathspecs or ["."]
    rc, out = git(["grep", "-l", "-I", "-F", "--untracked"] + patterns + ["--"] + specs, root, timeout=15)
    if rc not in (0, 1):
        return []
    return [p for p in out.splitlines() if p][:limit]


# Where each tool reads standing instructions: in the home folder, then in each folder up to the repository root.
INSTRUCTION_FILES = {
    "claude": ((".claude/CLAUDE.md",), ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude/CLAUDE.md")),
    "codex": ((".codex/AGENTS.md", ".codex/AGENTS.override.md"), ("AGENTS.md",)),
    "antigravity": (
        (".gemini/AGENTS.md", ".gemini/GEMINI.md", ".gemini/config/AGENTS.md", ".gemini/config/GEMINI.md",
         ".gemini/config/rules/*.md"),
        ("AGENTS.md", "GEMINI.md", ".agents/AGENTS.md", ".agents/GEMINI.md", ".agents/rules/*.md")),
}


def instruction_text(root, cwd=None, harness=None, limit=200000):
    """Text of the user's standing instructions, for one tool or for all of them."""
    tools = [INSTRUCTION_FILES[harness]] if harness else list(INSTRUCTION_FILES.values())
    places = [(os.path.expanduser("~"), at_home) for at_home, _ in tools]
    folder = os.path.abspath(cwd or root or ".")
    stop = os.path.abspath(root) if root else folder
    while True:
        places += [(folder, in_folder) for _, in_folder in tools]
        if folder in (stop, os.path.dirname(folder)):
            break
        folder = os.path.dirname(folder)
    folder = os.path.dirname(stop)
    while harness in (None, "claude") and folder != os.path.dirname(folder):  # Claude Code reads on above the repository
        places.append((folder, ("CLAUDE.md", "AGENTS.md")))
        folder = os.path.dirname(folder)
    seen, text = set(), ""
    for folder, names in places:
        for path in [p for name in names for p in sorted(glob.glob(os.path.join(glob.escape(folder), name)))]:
            real = os.path.realpath(path)
            if real in seen or not os.path.isfile(real) or len(text) >= limit:
                continue
            seen.add(real)
            try:
                with open(real, "r", encoding="utf-8", errors="replace") as fh:
                    text += fh.read(limit - len(text)) + "\n"
            except OSError:
                continue
    return text
