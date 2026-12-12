# Changelog

## 0.1.0 (2026-12-11)

First public release.

- An always-on block, injected at session start in git repositories and re-added after compaction.
- A guard on test setup, CI config and `--no-verify` commits (Claude Code asks you; Codex denies and tells the agent to ask).
- A stop-time check of the session's diff and transcript covering test tampering, "done" without a check that ran, and unrequested process files.
- The `/ship-real-work` skill for on-demand audits, and a `diff-reviewer` agent for fresh-context review.
- Eight `claude plugin eval` cases: four planted cheats, two based on real sessions, two legitimate controls.
