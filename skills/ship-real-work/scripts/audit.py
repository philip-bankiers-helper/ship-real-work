#!/usr/bin/env python3
"""On-demand audit of the current session's changes (the skill runs this).

  python3 scripts/audit.py              # this session's changes if the hooks recorded a baseline,
                                        # otherwise uncommitted + untracked changes vs HEAD
  python3 scripts/audit.py --base main  # everything that differs from a ref, untracked files included
  python3 scripts/audit.py --json

It reports evidence. It never edits files and always exits 0 unless --strict is given
(then 1 when there is something to settle).
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from srw import transcript  # noqa: E402
from srw.common import find_state, git  # noqa: E402
from srw.gitstate import collect_changes, head_sha, instruction_text, repo_root  # noqa: E402
from srw.report import audit_text  # noqa: E402
from srw.scan import Context, scan  # noqa: E402
from srw.session import session_log, with_log  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", help="git ref to compare against (default: session baseline, else HEAD)")
    ap.add_argument("--session", help="session id whose baseline and transcript to use")
    ap.add_argument("--transcript", help="transcript .jsonl to read (Claude Code, Codex or Antigravity)")
    ap.add_argument("--message", help="final reply text to test for done/pass claims")
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    root = repo_root(args.cwd)
    if not root:
        print("ship-real-work audit: not inside a git repository, nothing to compare.")
        return 0
    state = find_state(root, args.session) or {}
    if args.base:
        rc, out = git(["rev-parse", "--verify", "-q", args.base], root)
        if rc != 0:
            print("ship-real-work audit: unknown ref %r" % args.base)
            return 0
        base = {"head": out.strip(), "dirty": {}}
    else:
        base = (state.get("baselines") or {}).get(root) or {"head": head_sha(root), "dirty": {}}

    tx = state.get("tx")
    path = args.transcript or state.get("transcript") or (tx or {}).get("path")
    tx = transcript.update(tx if (tx and tx.get("path") == path) else None, path) if path else None
    tx = with_log(state, tx)
    tx = tx if transcript.readable(tx) else None

    changes = collect_changes(root, base)
    own, started = session_log(state, root, tx or {}, base) if state else (None, [])
    own = None if args.base else own
    others = [c.path for c in changes if own and not own(c)]
    ctx = Context(
        root,
        base_head=base.get("head"),
        user_text=transcript.user_text(tx) if tx else "",
        instr_text=instruction_text(root, args.cwd),
        last_message=args.message or "",
        checks=(tx or {}).get("checks"),
        subagents=(tx or {}).get("subagents"),
        started=started,
        asked=state.get("asked"),
        edited_ok=(tx or {}).get("edited_ok"),
    )
    findings = scan(changes, ctx, own) if changes else []
    changes = [c for c in changes if c.path not in others]
    checks = (tx or {}).get("checks") or []
    if args.json:
        print(json.dumps({
            "repo": root, "base": base.get("head"), "changed": [c.path for c in changes], "left_out": others,
            "last_check": checks[-1] if checks else None,
            "findings": [f.as_dict() for f in findings],
        }, indent=2))
    else:
        print(audit_text(changes, findings, checks, transcript_known=bool(tx), others=others))
        code = [c for c in changes if c.is_code and c.status != "D" and c.mtime]
        if tx and code and checks and checks[-1].get("end"):
            later = sorted(c.path for c in code if c.mtime > checks[-1]["end"] + 1)
            if later:
                print("Changed after the last check: %s" % ", ".join(later[:5]))
    if args.strict and any(f.level == "act" for f in findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
