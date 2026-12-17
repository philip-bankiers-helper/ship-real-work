"""Glue: baseline per repo, transcript cache, evaluation."""
import json
import os
import re
import shlex
import time

from . import patterns as P
from . import transcript
from .common import append_call, load_calls, snapshot_dir
from .gitstate import collect_changes, head_sha, instruction_text, make_baseline
from .ownership import owner, quiet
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
    tx = with_log(state, state.get("tx"))
    base = (state.get("baselines") or {}).get(root)
    floor = None
    if base is None:
        start = tx.get("first_ts") or state.get("created")
        base = {"head": head_sha(root), "dirty": {}}
        floor = (start - 5) if start else None
    changes = collect_changes(root, base, mtime_floor=floor)
    own, started = session_log(state, root, tx, base)
    if not any(own(c) for c in changes):
        return changes, [], None
    ctx = Context(
        root,
        base_head=base.get("head"),
        user_text=transcript.user_text(tx),
        instr_text=instruction_text(root, cwd),
        last_message=last_message if last_message is not None else tx.get("last_assistant", ""),
        checks=tx.get("checks") if transcript.readable(tx) else None,
        subagents=tx.get("subagents"),
        started=started,
        asked=state.get("asked"),
        edited_ok=tx.get("edited_ok"),
    )
    return changes, scan(changes, ctx, own), ctx


def session_log(state, root, tx, base):
    """From what the hooks logged: a function telling whether a Change is this session's own, and when its checks began."""
    mine, theirs = load_calls(state.get("session_id"), since=base.get("ts") or state.get("created") or 0)
    started = [r["t"] for r in mine if r.get("check") and not r.get("by")]  # its own checks, not its subagents'
    wrote = [r["paths"] for r in mine if "paths" in r]
    complete = state.get("started") or transcript.readable(tx)  # the log covers the whole session
    if complete and not wrote and not tx.get("edits"):
        return (lambda change: False), started  # nothing it ran could have edited files
    return owner(root, [p for paths in wrote for p in paths], theirs), started


def always_on_text():
    try:
        with open(ALWAYS_ON, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def always_on_already_present(root, cwd, harness):
    return MARKER in instruction_text(root, cwd, harness)


# --- PreToolUse: what a tool call writes -----------------------------------------

def _rel(path, root):
    if root and os.path.isabs(path):
        folder, name = os.path.split(path)  # git names the repository by its real path, tools may not
        try:
            return os.path.relpath(os.path.join(os.path.realpath(folder), name), os.path.realpath(root))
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


def call_targets(tool_name, tool_input):
    """(paths the call names for writing, its shell command or None)."""
    inp = tool_input if isinstance(tool_input, dict) else {}
    if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"):
        direct = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
        if direct:
            return [str(direct)], None
        # Codex apply_patch: file names are in the patch headers
        text = inp.get("command") or inp.get("patch") or inp.get("input") or json.dumps(inp)
        if isinstance(text, list):
            text = "\n".join(str(t) for t in text)
        return P.PATCH_FILE_HEADER.findall(str(text)), None
    if tool_name == "Bash":
        cmd = inp.get("command") or inp.get("cmd") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(t) for t in cmd)
        cmd = str(cmd)
        patched = P.PATCH_FILE_HEADER.findall(cmd) if "*** Begin Patch" in cmd else []
        return patched + shell_targets(cmd), cmd
    return [], None


def protected_targets(tool_name, tool_input, root):
    """(paths, bypass) for a tool call: test-setup paths it writes; whether it skips git hooks."""
    paths, cmd = call_targets(tool_name, tool_input)
    return _infra(paths, root), bool(cmd and P.COMMIT_BYPASS.search(cmd))


def note_call(session_id, payload, cwd):
    """Log a call that can edit files, with the paths it names, and any call that runs a check.

    Other sessions leave those files out. The time of the check covers a transcript that lags behind.
    """
    tool = payload.get("tool_name") or ""
    if tool.startswith("mcp__") and not transcript.can_edit(tool):
        return
    paths, cmd = call_targets(tool, payload.get("tool_input"))
    record = {"t": time.time()}
    if cmd is None or not quiet(cmd):
        record["paths"] = [os.path.realpath(os.path.join(cwd, p.strip().strip("'\""))) for p in paths]
    if transcript.is_check(cmd):
        record["check"] = True
    if len(record) > 1:
        _append(session_id, payload, record)


def _append(session_id, payload, record):
    if payload.get("subagent"):
        record["by"] = payload["subagent"]
    append_call(session_id, record)


# --- Antigravity: what its hooks report, in place of a transcript ------------------

def note_prompt(state, text):
    """Log a new request from the user. Every hook call repeats the latest one."""
    if text and text != state.get("prompt"):
        state["prompt"] = text
        append_call(state.get("session_id"), {"t": time.time(), "user": text[:transcript.MAX_USER_CHARS]})


def note_result(session_id, payload):
    """Log how a check ended, or that an edit went through. Refused calls don't get here."""
    paths, cmd = call_targets(payload.get("tool_name") or "", payload.get("tool_input"))
    failed, output = payload.get("failed"), payload.get("output") or ""
    if transcript.is_check(cmd):
        _append(session_id, payload, {"t": time.time(), "ran": transcript.check_record(cmd, time.time(), failed, output)})
    elif cmd is None and not failed:
        _append(session_id, payload, {"t": time.time(), "edited": paths})


def note_subagent_end(session_id, subagent):
    """A subagent may have checked the work in ways that aren't commands, such as in a browser."""
    append_call(session_id, {"t": time.time(), "by": subagent, "ended": True})


def with_log(state, tx):
    """The transcript's content, completed with what the hooks logged."""
    tx = dict(tx or transcript.fresh())
    if not state.get("prompt") and not state.get("results"):
        return tx
    mine, _theirs = load_calls(state.get("session_id"))
    tx["user"] = [r["user"] for r in mine if r.get("user")] + tx["user"]
    editors = set(r["by"] for r in mine if r.get("by") and (r.get("paths") or r.get("edited")))
    tx["subagents"] = list(tx.get("subagents") or []) + [  # one that changed files didn't only check them
        r["t"] for r in mine if r.get("ended") and r["by"] not in editors]
    if state.get("results"):
        tx["checks"] = [dict(r["ran"], by=r["by"]) if r.get("by") else r["ran"] for r in mine if r.get("ran")]
        tx["edited_ok"] = [p for r in mine for p in r.get("edited") or []]
        tx["offset"] = tx["offset"] or 1  # what ran is known even when the transcript can't be read
    elif tx["format"] == "antigravity":
        tx["offset"] = 0  # these hooks don't report results (an import of the Claude Code version does this)
    if (tx.get("reply_at") or 0) + 1 < max([r["t"] for r in mine if not r.get("user")] or [0]):
        tx["last_assistant"] = ""  # the reply to this request isn't in the transcript yet
    return tx
