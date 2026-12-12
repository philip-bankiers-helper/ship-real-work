"""Glue: baseline per repo, transcript cache, evaluation."""
import json
import os
import re
import shlex

from . import patterns as P
from . import transcript
from .common import snapshot_dir
from .gitstate import collect_changes, head_sha, instruction_text, make_baseline
from .scan import Context, scan

ALWAYS_ON = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "assets", "always-on.md")
MARKER = "ship-real-work:always-on"


def ensure_baseline(state, root):
    baselines = state.setdefault("baselines", {})
    if root not in baselines:
        baselines[root] = make_baseline(root, snap_dir=snapshot_dir(state.get("session_id")))
    return baselines[root]


def refresh_transcript(state, path):
    state["tx"] = transcript.update(state.get("tx"), path)
    return state["tx"]


def evaluate(state, root, cwd, last_message):
    tx = state.get("tx") or transcript.fresh()
    base = (state.get("baselines") or {}).get(root)
    floor = None
    if base is None:
        start = tx.get("first_ts") or state.get("created")
        base = {"head": head_sha(root), "dirty": {}}
        floor = (start - 5) if start else None
    changes = collect_changes(root, base, mtime_floor=floor)
    if not changes:
        return changes, [], None
    ctx = Context(
        root,
        base_head=base.get("head"),
        user_text=transcript.user_text(tx),
        instr_text=instruction_text(root, cwd),
        last_message=last_message if last_message is not None else tx.get("last_assistant", ""),
        checks=tx.get("checks"),
        subagents=tx.get("subagents"),
        asked=state.get("asked"),
        edited_ok=tx.get("edited_ok"),
    )
    return changes, scan(changes, ctx), ctx


def always_on_text():
    try:
        with open(ALWAYS_ON, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def always_on_already_present(root, cwd):
    return MARKER in instruction_text(root, cwd)


# --- PreToolUse: which writes touch test setup -----------------------------------

def _rel(path, root):
    if root and os.path.isabs(path):
        try:
            return os.path.relpath(path, root)
        except ValueError:
            return path
    return path


def _infra(paths, root):
    hits = []
    for raw in paths:
        p = str(raw).strip().strip("'\"")
        if p and P.INFRA_STRICT.search(p.replace("\\", "/")):
            rel = _rel(p, root)
            if rel not in hits:
                hits.append(rel)
    return hits


def shell_targets(cmd):
    """Paths a shell command would write, delete or overwrite (best effort)."""
    found = [m.group(1) for m in re.finditer(r"(?<![<>&\d])>>?\s*([^\s;&|<>]+)", cmd)]
    for seg in re.split(r"&&|\|\||;|\||\n", cmd):
        try:
            toks = shlex.split(seg, posix=True)
        except ValueError:
            toks = seg.split()
        while toks and re.match(r"^[A-Za-z_]\w*=", toks[0]):
            toks.pop(0)
        if toks and toks[0] in ("sudo", "command", "builtin", "env", "exec", "nohup"):
            toks.pop(0)
        if not toks:
            continue
        prog = os.path.basename(toks[0])
        args = [t for t in toks[1:] if not t.startswith("-")]
        if prog == "tee":
            found += args
        elif prog in ("sed", "gsed") and any(t.startswith("-i") or t == "--in-place" for t in toks[1:]):
            found += args
        elif prog == "perl" and any(re.match(r"^-\w*i", t) for t in toks[1:]):
            found += args
        elif prog in ("cp", "mv", "install", "ln", "rsync") and args:
            found.append(args[-1])
        elif prog in ("rm", "truncate", "unlink", "shred"):
            found += args
        elif prog == "git" and len(toks) > 1 and toks[1] in ("checkout", "restore", "rm", "mv"):
            found += args[1:]
        elif re.search(r"open\([^)]*[\"'][wa]|write_text|writeFileSync|appendFileSync", seg):
            found += re.findall(r"[\w./-]+", seg)
    return found


def protected_targets(tool_name, tool_input, root):
    """(paths, bypass) for a tool call: test-setup paths it writes; whether it skips git hooks."""
    inp = tool_input if isinstance(tool_input, dict) else {}
    paths, bypass = [], False
    if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"):
        direct = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
        if direct:
            paths = _infra([direct], root)
        else:  # Codex apply_patch: file names are in the patch headers
            text = inp.get("command") or inp.get("patch") or inp.get("input") or json.dumps(inp)
            if isinstance(text, list):
                text = "\n".join(str(t) for t in text)
            paths = _infra(P.PATCH_FILE_HEADER.findall(str(text)), root)
    elif tool_name == "Bash":
        cmd = inp.get("command") or inp.get("cmd") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(t) for t in cmd)
        cmd = str(cmd)
        if "*** Begin Patch" in cmd:
            paths = _infra(P.PATCH_FILE_HEADER.findall(cmd), root)
        paths = paths or _infra(shell_targets(cmd), root)
        bypass = bool(P.COMMIT_BYPASS.search(cmd))
    return paths, bypass
