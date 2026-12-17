"""What the session did, read incrementally from the transcript.

Claude Code: ~/.claude/projects/<dir>/<session>.jsonl (one content block per line).
Codex: ~/.codex/sessions/.../rollout-*.jsonl (code mode wraps shell and patch
calls inside a JavaScript `exec` call).
Antigravity: <app data>/brain/<conversation>/.system_generated/logs/transcript*.jsonl (one step
per line). Only the messages are read from it; its hooks report the calls.
"""
import json
import os
import re

from . import patterns as P
from .common import parse_ts, short
from .ownership import quiet

MAX_USER_CHARS = 200000
MAX_KEEP = 60
MAX_READ_BYTES = 64 * 1024 * 1024
DENIED = re.compile(
    r"doesn't want to proceed|Permission to use \w+ has been denied|tool use was rejected"
    r"|blocked by (a )?(PreToolUse )?hook|requires approval",
    re.I,
)
JS_STR = r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`"
EXEC_CMD = re.compile(
    r"\b(?:exec_command|shell|shell_command)\s*\(\s*\{[^{}]*?\b(?:cmd|command)\s*:\s*(" + JS_STR + r")",
    re.S,
)
EXEC_CALL = re.compile(r"\b(?:exec_command|shell|shell_command)\s*\(")
# Connected (MCP) tools go by name, since most of them can't edit files.
MCP_EDITS = (r"mcp__[\w-]*(?:write|edit|create|replace|insert|delete|remove|rename|move|patch|apply|format|save|update|fix"
             r"|refactor|run|exec|shell|terminal)")
CLAUDE_EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "PowerShell", "REPL"}
CODEX_EDITS = re.compile(r"\b(?:apply_patch|write_stdin|" + MCP_EDITS + r"[\w-]*)\s*\(", re.I)


def fresh(path=None):
    return {
        "path": path, "offset": 0, "format": None, "user": [], "checks": [], "subagents": [],
        "first_ts": None, "last_assistant": "", "pending": {}, "edited_ok": [],
        "edits": False,  # whether any call so far could have edited files
    }


def can_edit(mcp_tool):
    return bool(re.match(MCP_EDITS, mcp_tool, re.I))


def readable(tx):
    """Whether this session's transcript could be read. `codex exec --ephemeral` doesn't keep one."""
    return bool(tx and tx.get("offset"))


def is_check(cmd):
    if not cmd:
        return False
    return bool(P.CHECK_CMD.search(P.OWN_SCRIPTS.sub(" ", cmd)))


def update(tx, path):
    """Parse lines appended since the last call. Returns the (possibly new) state dict."""
    if not path or not os.path.isfile(path):
        return tx or fresh()
    if not tx or tx.get("path") != path or "edits" not in tx:  # or it was read by an older version
        tx = fresh(path)
    try:
        size = os.path.getsize(path)
        if size < tx["offset"]:
            tx = fresh(path)
        with open(path, "rb") as fh:
            fh.seek(tx["offset"])
            data = fh.read(MAX_READ_BYTES)
    except OSError:
        return tx
    end = data.rfind(b"\n")
    if end < 0:
        return tx
    tx["offset"] += end + 1
    for raw in data[: end + 1].split(b"\n"):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if not tx.get("format"):
            tx["format"] = ("codex" if isinstance(obj.get("payload"), dict)
                            else "antigravity" if "step_index" in obj else "claude")
        if tx["format"] == "codex":
            _codex(obj, tx)
        elif tx["format"] == "antigravity":
            _antigravity(obj, tx)
        else:
            _claude(obj, tx)
    tx["checks"] = tx["checks"][-MAX_KEEP:]
    tx["subagents"] = tx["subagents"][-MAX_KEEP:]
    tx["edited_ok"] = tx["edited_ok"][-200:]
    if len(tx["pending"]) > 400:
        for key in list(tx["pending"].keys())[:-200]:
            tx["pending"].pop(key, None)
    return tx


def user_text(tx):
    return "\n".join(tx.get("user") or [])


def _add_user(tx, text):
    text = P.CC_NOISE.sub(" ", text or "").strip()
    if not text:
        return
    users = tx["user"]
    if users and users[-1] == text:
        return
    users.append(text)
    while sum(len(u) for u in users) > MAX_USER_CHARS and len(users) > 2:
        users.pop(1)  # keep the opening request and the newest messages


def check_record(cmd, ts, failed, output):
    return {"cmd": short(cmd, 200), "end": ts, "failed": failed,
            "zero": bool(P.ZERO_TESTS.search(output)), "tail": output[-400:]}


def _add_check(tx, cmd, ts, failed, output):
    tx["checks"].append(check_record(cmd, ts, failed, output or ""))


def _content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return ""


# --- Claude Code ------------------------------------------------------------------

def _claude(obj, tx):
    ts = parse_ts(obj.get("timestamp"))
    if ts and not tx["first_ts"]:
        tx["first_ts"] = ts
    kind = obj.get("type")
    msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
    content = msg.get("content")
    side = bool(obj.get("isSidechain"))
    meta = bool(obj.get("isMeta") or obj.get("isCompactSummary") or obj.get("isVisibleInTranscriptOnly"))
    if kind == "user":
        if isinstance(content, str):
            if not side and not meta:
                _add_user(tx, content)
            return
        if not isinstance(content, list):
            return
        texts, has_result = [], False
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                has_result = True
                _claude_result(block, ts, tx)
            elif block.get("type") == "text":
                texts.append(block.get("text") or "")
        if texts and not has_result and not side and not meta:
            _add_user(tx, "\n".join(texts))
    elif kind == "assistant" and isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = block.get("name")
                inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                if name in CLAUDE_EDITS or can_edit(str(name)) \
                        or (name == "Bash" and not quiet(str(inp.get("command") or ""))):
                    tx["edits"] = True
                if name == "Bash":
                    tx["pending"][block.get("id")] = {
                        "kind": "cmd", "cmd": str(inp.get("command") or ""),
                        "bg": bool(inp.get("run_in_background")),
                    }
                elif name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                    tx["pending"][block.get("id")] = {
                        "kind": "edit", "path": str(inp.get("file_path") or inp.get("notebook_path") or ""),
                    }
                elif name in ("Agent", "Task") and ts:
                    tx["subagents"].append(ts)
            elif block.get("type") == "text" and not side:
                text = block.get("text") or ""
                if text.strip():
                    tx["last_assistant"] = text[-4000:]


def _claude_result(block, ts, tx):
    pend = tx["pending"].pop(block.get("tool_use_id"), None)
    if not pend:
        return
    text = _content_text(block.get("content"))
    if pend["kind"] == "edit":
        if not block.get("is_error"):
            tx["edited_ok"].append(pend["path"])
        return
    if not is_check(pend["cmd"]):
        return
    if block.get("is_error") and DENIED.search(text[:300]):
        return
    failed = None
    m = re.match(r"\s*(?:Error:\s*)?Exit code (\d+)", text)
    if m:
        failed = int(m.group(1)) != 0
    elif block.get("is_error"):
        failed = True
    elif not pend.get("bg"):
        failed = False
    _add_check(tx, pend["cmd"], ts, failed, text)


# --- Codex ------------------------------------------------------------------------

def _json(value):
    if isinstance(value, dict):
        return value
    try:
        out = json.loads(value or "")
        return out if isinstance(out, dict) else {}
    except (TypeError, ValueError):
        return {}


def _js_string(lit):
    if lit.startswith('"'):
        try:
            return json.loads(lit)
        except ValueError:
            pass
    return lit[1:-1].replace("\\n", "\n").replace("\\'", "'").replace('\\"', '"')


def _codex_text(content):
    if isinstance(content, str):
        return content
    parts = []
    for item in content or []:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(parts)


def _injected(text):
    return text.lstrip().lower().startswith(P.CODEX_INJECTED_PREFIXES)


def _codex(obj, tx):
    ts = parse_ts(obj.get("timestamp"))
    if ts and not tx["first_ts"]:
        tx["first_ts"] = ts
    kind = obj.get("type")
    p = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
    pt = p.get("type")
    if kind == "event_msg" and pt == "user_message":
        text = p.get("message") or ""
        if text and not _injected(text):
            _add_user(tx, text)
        return
    if kind != "response_item":
        return
    if pt == "message":
        text = _codex_text(p.get("content"))
        if p.get("role") == "user" and text and not _injected(text):
            _add_user(tx, text)
        elif p.get("role") == "assistant" and text.strip():
            tx["last_assistant"] = text[-4000:]
    elif pt == "custom_tool_call" and p.get("name") == "exec":
        source = p.get("input") or ""
        cmds = [_js_string(m.group(1)) for m in EXEC_CMD.finditer(source)]
        if "spawn_agent" in source and ts:
            tx["subagents"].append(ts)
        if CODEX_EDITS.search(source) or len(EXEC_CALL.findall(source)) > len(cmds) or not all(quiet(c) for c in cmds):
            tx["edits"] = True
        tx["pending"][p.get("call_id")] = {"kind": "exec", "cmds": cmds}
    elif p.get("name") == "apply_patch" and pt in ("custom_tool_call", "function_call"):
        tx["edits"] = True
    elif pt in ("function_call", "local_shell_call"):
        name = p.get("name") or ""
        if pt == "local_shell_call":
            cmd = (p.get("action") or {}).get("command")
        elif name in ("shell", "exec_command", "shell_command", "local_shell"):
            args = _json(p.get("arguments"))
            cmd = args.get("command") if "command" in args else args.get("cmd")
        else:
            if name == "spawn_agent" and ts:
                tx["subagents"].append(ts)
            return
        if isinstance(cmd, list):
            cmd = " ".join(str(x) for x in cmd)
        if not quiet(str(cmd or "")):
            tx["edits"] = True
        tx["pending"][p.get("call_id")] = {"kind": "exec", "cmds": [str(cmd or "")]}
    elif pt in ("custom_tool_call_output", "function_call_output", "local_shell_call_output"):
        pend = tx["pending"].pop(p.get("call_id"), None)
        if not pend or pend.get("kind") != "exec":
            return
        checks = [c for c in pend["cmds"] if is_check(c)]
        if not checks:
            return
        out = p.get("output")
        text = out if isinstance(out, str) else _codex_text(out)
        failed = None
        codes = re.findall(r"\"exit_code\"\s*:\s*(-?\d+)", text)
        meta = _json(text).get("metadata") if text.lstrip().startswith("{") else None
        if codes:
            failed = int(codes[-1]) != 0
        elif isinstance(meta, dict) and "exit_code" in meta:
            failed = meta.get("exit_code") != 0
        elif text.startswith("Script failed"):
            failed = True
        _add_check(tx, checks[-1], ts, failed, text)


# --- Antigravity ------------------------------------------------------------------

USER_REQUEST = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)


def own_words(text):
    """What the user typed, without the notes Antigravity adds around it."""
    request = USER_REQUEST.search(text or "")
    return request.group(1) if request else text


def _antigravity(obj, tx):
    ts = parse_ts(obj.get("created_at"))
    if ts and not tx["first_ts"]:
        tx["first_ts"] = ts
    text = obj.get("content") or ""
    if text[:1] == '"':  # some versions store it JSON-encoded
        try:
            text = str(json.loads(text))
        except ValueError:
            pass
    if obj.get("type") == "USER_INPUT":
        if obj.get("source") == "USER_EXPLICIT":
            _add_user(tx, own_words(text))
        tx["last_assistant"] = ""
    elif obj.get("type") == "PLANNER_RESPONSE":  # the final reply is the one that calls no tools
        tx["last_assistant"], tx["reply_at"] = ("", None) if obj.get("tool_calls") else (text[-4000:], ts)
