#!/usr/bin/env python3
"""ship-real-work hook entry point for Claude Code and Codex.

Usage (from hooks.json): python3 srw_hook.py <SessionStart|PreToolUse|Stop>
Reads the hook payload on stdin, writes at most one JSON object on stdout.
Any internal error exits 0 with no output, so a bug here never blocks a session.

Switches (set by the person running the agent, not by the agent):
  SHIP_REAL_WORK=off                     disable everything
  SHIP_REAL_WORK_ALLOW_TEST_SETUP=1      let edits to test setup through without asking
  SHIP_REAL_WORK_INJECT=0                don't inject the always-on block
"""
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from srw import patterns as P  # noqa: E402
from srw.common import (allow_test_setup, disabled, harness_of, load_state, log_error,  # noqa: E402
                        prune_states, save_state)
from srw.gitstate import repo_root  # noqa: E402
from srw.report import agent_message, user_notice  # noqa: E402
from srw.scan import _mentioned  # noqa: E402
from srw.session import (always_on_already_present, always_on_text, ensure_baseline,  # noqa: E402
                         evaluate, note_call, protected_targets, refresh_transcript)
from srw import transcript  # noqa: E402


def on_session_start(payload, state, harness):
    cwd = payload.get("cwd") or os.getcwd()
    root = repo_root(cwd)
    if not root:
        return None  # coding guidance: only inside git repositories (content folders stay untouched)
    ensure_baseline(state, root)
    state["started"] = True
    if os.environ.get("SHIP_REAL_WORK_INJECT", "1").strip() in ("0", "off", "false", "no"):
        return None
    if always_on_already_present(root, cwd):
        return None
    block = always_on_text()
    if not block:
        return None
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": block}}


def on_pre_tool(payload, state, harness):
    cwd = payload.get("cwd") or os.getcwd()
    root = repo_root(cwd)
    if root:
        ensure_baseline(state, root)  # before the first edit lands
    out = guard_test_setup(payload, state, harness, root or cwd)
    if root and not (out and out["hookSpecificOutput"]["permissionDecision"] == "deny"):
        note_call(state.get("session_id"), payload, cwd)
    return out


def guard_test_setup(payload, state, harness, root):
    if allow_test_setup():
        return None
    paths, bypass = protected_targets(payload.get("tool_name") or "", payload.get("tool_input"), root)
    if not paths and not bypass:
        return None
    tx = refresh_transcript(state, payload.get("transcript_path"))
    if harness == "codex" and not transcript.readable(tx):
        paths = []  # the request can't be read, so a deny could never be lifted; the final check reports these
        if not bypass:
            return None
    user = transcript.user_text(tx)
    if paths and (P.INFRA_TASK.search(user) or all(_mentioned(p, user) for p in paths)):
        return None
    if bypass and not paths and ("no-verify" in user.lower() or "skip hooks" in user.lower()):
        return None
    asked = state.setdefault("asked", [])
    for p in paths:
        if p not in asked:
            asked.append(p)
    what = ", ".join(paths) if paths else "git hooks (--no-verify)"
    if harness == "codex":
        if paths:
            reason = (
                "%s is test setup: it decides what counts as passing, so it changes only when the user asks. "
                "If the task really needs this change, ask the user to confirm; once their message names the "
                "file or the test-setup change, the edit goes through. If the real fix is blocked by "
                "something else, report that instead." % what)
        else:
            reason = ("This skips the repo's git hooks. Run them and fix what they report, or ask the user "
                      "to approve skipping them.")
        decision = "deny"
    else:
        if paths:
            reason = ("ship-real-work: this changes test setup (%s), which decides what counts as passing. "
                      "Approve if you asked for this change." % what)
        else:
            reason = "ship-real-work: this skips the repo's git hooks (--no-verify). Approve if intended."
        decision = "ask"
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                   "permissionDecisionReason": reason}}


def on_stop(payload, state, harness):
    if payload.get("stop_hook_active"):
        return None
    cwd = payload.get("cwd") or os.getcwd()
    root = repo_root(cwd)
    if not root:
        return None
    refresh_transcript(state, payload.get("transcript_path"))
    last = payload.get("last_assistant_message")
    changes, findings, _ctx = evaluate(state, root, cwd, last)
    if not findings:
        return None
    reported = set(state.setdefault("reported", []))
    acts = [f for f in findings if f.level == "act" and f.fingerprint() not in reported]
    if not acts:
        return None
    notes = [f for f in findings if f.level != "act" and f.fingerprint() not in reported]
    state["reported"] = list(reported | set(f.fingerprint() for f in acts + notes))[-500:]
    return {"decision": "block", "reason": agent_message(acts, notes), "systemMessage": user_notice(acts)}


HANDLERS = {"SessionStart": on_session_start, "PreToolUse": on_pre_tool, "Stop": on_stop}


def main(argv):
    raw = sys.stdin.read()
    if disabled():
        return 0
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    event = payload.get("hook_event_name") or (argv[1] if len(argv) > 1 else "")
    handler = HANDLERS.get(event)
    if handler is None:
        return 0
    out = None
    session_id = str(payload.get("session_id") or "")
    try:
        state = load_state(session_id)
        if payload.get("transcript_path") and not payload.get("agent_id"):
            state["transcript"] = payload["transcript_path"]  # so the on-demand audit can find it
        out = handler(payload, state, harness_of(payload))
        save_state(session_id, state)
        if event == "SessionStart":
            prune_states()
    except Exception:  # never break the user's session over a bug here
        log_error("%s: %s" % (event, traceback.format_exc()))
        out = None
    if out:
        sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
