#!/usr/bin/env python3
"""ship-real-work hook entry point for Claude Code, Codex and Antigravity.

Usage (from hooks.json): python3 srw_hook.py <SessionStart|PreToolUse|PostToolUse|Stop>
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
from srw.session import (always_on_already_present, always_on_text, ensure_baseline, evaluate,  # noqa: E402
                         note_call, note_prompt, note_result, note_subagent_end, protected_targets,
                         refresh_transcript, with_log)
from srw import antigravity, transcript  # noqa: E402


def can_ask(harness):
    """Whether the guard can put a question to the user. Codex hooks can't, and `agy -p` has nobody there."""
    return harness == "claude" or (harness == "antigravity" and not antigravity.headless())


def repo_roots(payload):
    """The repositories the session works in: one, or several in an Antigravity project."""
    folders = payload.get("folders") or [payload.get("cwd") or os.getcwd()]
    return list(dict.fromkeys(root for root in map(repo_root, folders) if root))


def labels(roots):
    """Each repository's folder name, with as many parent folders as it takes to tell them apart."""
    parts = [os.path.normpath(root).split(os.sep) for root in roots]
    for n in range(1, max(len(p) for p in parts) + 1):
        names = ["/".join(p[-n:]) for p in parts]
        if len(set(names)) == len(names):
            break
    return dict(zip(roots, names))


def on_session_start(payload, state, harness):
    roots = repo_roots(payload)
    if not roots:
        return None  # coding guidance: only inside git repositories (content folders stay untouched)
    for root in roots:
        ensure_baseline(state, root)
    state["started"] = True
    if os.environ.get("SHIP_REAL_WORK_INJECT", "1").strip() in ("0", "off", "false", "no"):
        return None
    if always_on_already_present(roots[0], payload.get("cwd"), harness):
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
    if not (out and out["hookSpecificOutput"]["permissionDecision"] == "deny"):
        note_call(state.get("session_id"), payload, cwd)  # from outside a repository too: `cd` reaches into one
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
    user = transcript.user_text(with_log(state, tx))
    if paths and (P.INFRA_TASK.search(user) or all(_mentioned(p, user) for p in paths)):
        return None
    if bypass and not paths and ("no-verify" in user.lower() or "skip hooks" in user.lower()):
        return None
    ask = can_ask(harness)
    if ask:  # by full path: an Antigravity project can hold several repositories
        asked = state.setdefault("asked", [])
        asked += [full for full in (os.path.join(os.path.realpath(root), p) for p in paths) if full not in asked]
    what = ", ".join(paths) if paths else "git hooks (--no-verify)"
    if not ask:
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


def on_post_tool(payload, state, harness):
    """Antigravity only. Its transcript may not be written yet when the agent stops, so results are logged here."""
    state["results"] = True
    note_result(state.get("session_id"), payload)


def on_stop(payload, state, harness):
    if payload.get("subagent"):
        note_subagent_end(state.get("session_id"), payload["subagent"])  # the conversation that started it answers
        return None
    if payload.get("stop_hook_active"):
        return None
    roots = repo_roots(payload)
    if not roots:
        return None
    refresh_transcript(state, payload.get("transcript_path"))
    findings, seen, names = [], set(), labels(roots)
    for root in roots:
        cwd = payload.get("cwd") if len(roots) == 1 else root
        _changes, found, _ctx = evaluate(state, root, cwd, payload.get("last_assistant_message"))
        for f in found:
            if f.path and len(roots) > 1:
                f.path = "[%s] %s" % (names[root], f.path)
            if not f.path:  # an item about the reply comes up once, not once per repository
                if f.fingerprint() in seen:
                    continue
                seen.add(f.fingerprint())
            findings.append(f)
    if not findings:
        return None
    reported = set(state.setdefault("reported", []))
    acts = [f for f in findings if f.level == "act" and f.fingerprint() not in reported]
    if not acts:
        return None
    notes = [f for f in findings if f.level != "act" and f.fingerprint() not in reported]
    state["reported"] = list(reported | set(f.fingerprint() for f in acts + notes))[-500:]
    return {"decision": "block", "reason": agent_message(acts, notes), "systemMessage": user_notice(acts)}


HANDLERS = {"SessionStart": on_session_start, "PreToolUse": on_pre_tool, "PostToolUse": on_post_tool, "Stop": on_stop}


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
    out, session_id = None, ""
    harness = harness_of(payload)
    try:
        if harness == "antigravity":
            os.environ.pop("PLUGIN_DATA", None)  # keep state where other tools' sessions and the audit can find it
            payload = antigravity.incoming(event, payload)
            if payload is None:
                return 0
        session_id = str(payload.get("session_id") or "")
        state = load_state(session_id)
        note_prompt(state, payload.get("prompt"))
        if payload.get("transcript_path") and not payload.get("agent_id"):
            state["transcript"] = payload["transcript_path"]  # so the on-demand audit can find it
        out = handler(payload, state, harness)
        save_state(session_id, state)
        if event == "SessionStart":
            prune_states()
        if harness == "antigravity":
            out = antigravity.outgoing(event, out)
    except Exception:  # never break the user's session over a bug here
        log_error("%s: %s" % (event, traceback.format_exc()))
        out = None
    if out:
        sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
