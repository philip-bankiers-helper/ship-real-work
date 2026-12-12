# Contributing

Thanks for helping. A few things keep this project useful:

- **Tests come with every check.** `python3 -m unittest discover -s tests -v` runs everything on the standard library. A new or changed check needs a planted case it catches and a legitimate case it stays quiet on (see `tests/test_ship_real_work.py`), plus a row in [`findings.md`](skills/ship-real-work/references/findings.md).
- **Precision over recall.** A check that flags honest work costs every user a detour; a missed cheat costs one review. If a check is noisy, make it a note or drop it.
- **Evidence, not verdicts.** Findings say what changed and where. The agent and the user decide what it means.
- **Keep detection details out of the agent-facing text.** `SKILL.md` and `assets/always-on.md` describe the behaviour we want; `scripts/srw/patterns.py` holds the specifics.
- **Both tools, one output.** Hook output has to stay within the JSON that both Claude Code and Codex accept. Codex rejects unknown keys and supports only `deny` in PreToolUse.
- **Python 3.9, standard library only**, so the hooks run on a stock Mac.

Working on this repository with the plugin installed: the test suite contains the very strings the stop-time check looks for, and the CI workflow counts as test setup, so the check will flag both. Start your agent with `SHIP_REAL_WORK=off`, or let it explain the flagged lines.
