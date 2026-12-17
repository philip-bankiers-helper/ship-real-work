"""Antigravity's hook payloads and replies, translated to and from the shape the other tools share.

Antigravity sends camelCase JSON, has its own tool names and expects its own replies:
https://antigravity.google/docs/hooks. Versions before App 2.38 and CLI 1.5.22 don't say which
conversation is the top-level one; there the user's request and the final reply count as unknown.
"""
import json
import os
import re
import struct
import sys

from .common import run
from .transcript import own_words

WRITES = ("write_file", "edit_file",
          "write_to_file", "replace_file_content", "multi_replace_file_content")  # names used before mid-2026
ENDED_ITS_TURN = ("NO_TOOL_CALL", "model_stop", "", None)  # not cancelled, failed or waiting for an answer
EXIT_CODE = re.compile(r"\bexit(?:ed)?(?: with)?(?: exit)?(?: code| status)?:?\s+(-?\d+)\b", re.I)
DRIVEN = ("p", "print", "prompt", "input-format", "output-format")  # `agy` flags for runs a program drives
PROC = "/proc"  # Linux's process table


def incoming(event, payload):
    """The payload as the handlers expect it, or None when there is nothing for them to do."""
    own, top = payload.get("conversationId"), payload.get("rootConversationId")
    subagent = bool(top) and top != own
    folders = [f for f in [payload.get("cwd")] + list(payload.get("workspacePaths") or []) if f]
    if not folders:
        return None  # a conversation without a project
    if event == "Stop" and payload.get("terminationReason") not in ENDED_ITS_TURN:
        return None
    out = {"session_id": top or own, "cwd": folders[0], "folders": folders,
           "stop_hook_active": bool(payload.get("continuationActive"))}
    if subagent:  # the top-level conversation answers for it; its "user" is the agent that started it
        out["subagent"] = own
    elif top:
        out["prompt"] = own_words(payload.get("lastUserInput"))
        out["transcript_path"] = payload.get("transcriptPath")
    call = payload.get("toolCall")
    if isinstance(call, dict):
        _tool(call, out)
    if event == "PostToolUse":
        out["failed"], out["output"] = _outcome(out.get("tool_name"), str(payload.get("result") or ""),
                                                str(payload.get("error") or ""))
    return out


def outgoing(event, out):
    """The handler's answer in Antigravity's format. None prints nothing, which leaves its own prompts in place."""
    if not out:
        return None
    special = out.get("hookSpecificOutput") or {}
    if event == "SessionStart":
        return {"injectSteps": [{"systemMessage": {"systemMessage": special["additionalContext"]}}]}
    if event == "PreToolUse":  # force_ask: a saved "always allow" doesn't answer for the user
        decision = "force_ask" if special["permissionDecision"] == "ask" else "deny"
        return {"decision": decision, "reason": special["permissionDecisionReason"]}
    return {"decision": "continue", "reason": out["reason"]}


def headless():
    """Whether a program drives this `agy` (`agy -p`, or prompts streamed in): nobody is there to answer.

    A question then ends the run, or Antigravity says yes to it itself. Hooks aren't told, so this
    looks at the arguments that started `agy`.
    """
    pid = os.getppid()
    for _ in range(2):  # there may be a shell in between
        parent, args = _process(pid)
        if not args:
            return False
        if os.path.basename(args[0]) in ("agy", "antigravity"):
            return _driven(args[1:])  # an editor's `agy acp` takes none of these flags
        if not parent:
            return False
        pid = parent
    return False


def _driven(args):
    for arg in args:
        name = arg.split("=")[0]
        long_flag = name.startswith("--") and name[2:] in DRIVEN
        short_flags = re.fullmatch(r"-[A-Za-z]+", name) and "p" in name  # -p, alone or among other one-letter flags
        if long_flag or short_flags:
            return True
    return False


def _process(pid):
    """(parent, arguments exactly as given) of a process; None for either where it can't be read."""
    try:  # Linux, where `ps` may not be installed
        with open(os.path.join(PROC, str(pid), "stat"), "rb") as fh:
            parent = fh.read().rsplit(b")", 1)[1].split()[1].decode()  # after the program's name, which may hold ")"
        with open(os.path.join(PROC, str(pid), "cmdline"), "rb") as fh:
            return parent, [a.decode("utf-8", "replace") for a in fh.read().split(b"\0")[:-1]]
    except (OSError, IndexError):
        pass
    _code, line = run(["ps", "-o", "ppid=,command=", "-p", str(pid)], "/", timeout=5)
    words = line.split()
    raw = _darwin_arguments(int(pid)) if sys.platform == "darwin" else None
    args = [a.decode("utf-8", "replace") for a in raw] if raw else words[1:]  # ps joins them with spaces
    return (words[0] if words else None), (args or None)


def _darwin_arguments(pid):
    try:
        import ctypes  # here, not at the top: some Python builds lack it, and only this needs it
        import ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c"))
        size = ctypes.c_size_t(1 << 20)  # ARG_MAX
        buf = ctypes.create_string_buffer(size.value)
        mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
        if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
            return None
        data = buf.raw[:size.value]
        argc, = struct.unpack_from("i", data)
        rest = data[4:]
        rest = rest[rest.index(b"\0"):].lstrip(b"\0")  # after the program's path
        return rest.split(b"\0")[:argc]
    except (ImportError, OSError, ValueError, AttributeError, TypeError, struct.error):
        return None


def _tool(call, out):
    """Name the call the way the other tools do."""
    name, args = str(call.get("name") or ""), call.get("args")
    args = dict((k, _plain(v)) for k, v in args.items()) if isinstance(args, dict) else {}
    out["tool_name"], out["tool_input"] = name, args
    if name == "run_command":
        out["tool_name"], out["tool_input"] = "Bash", {"command": args.get("CommandLine") or ""}
        out["cwd"] = args.get("Cwd") or out["cwd"]
    elif name == "manage_task":  # can type into a running command
        typed = args.get("Input") if args.get("Action") == "send_input" else ""
        out["tool_name"], out["tool_input"] = "Bash", {"command": typed or ""}
    elif name in WRITES:
        path = str(args.get("Path") or args.get("TargetFile") or "")
        out["tool_name"], out["tool_input"] = "Write", {"file_path": path}
        out["cwd"] = next((f for f in out["folders"] if path.startswith(os.path.join(f, ""))), out["cwd"])
    elif name == "call_mcp_tool":
        out["tool_name"] = "mcp__%s__%s" % (_word(args.get("ServerName")), _word(args.get("ToolName")))
    elif name.startswith("mcp_"):
        out["tool_name"] = "mcp__" + _word(name[4:])


def _word(name):
    """Server names are passed as configured, and may hold dots, slashes or spaces."""
    return re.sub(r"[^\w-]", "_", str(name or ""))


def _plain(value):
    """Some versions send text arguments JSON-encoded a second time."""
    if isinstance(value, str) and len(value) > 1 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _outcome(tool, result, error):
    """(whether the call failed, or None when that isn't known; what it printed).

    Only a command's result has an exit code: an edit's may quote the lines it changed.
    """
    code = EXIT_CODE.search((error or result)[:300]) if tool == "Bash" else None
    failed = int(code.group(1)) != 0 if code else (True if error else None)
    return failed, "\n".join(t for t in (error, result) if t)
