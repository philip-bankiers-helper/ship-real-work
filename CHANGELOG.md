# Changelog

## 0.1.1 (2026-12-16)

Fixes two false alarms and a loop. Codex will ask you to approve the hooks again after this update.

- **Updating the plugin no longer traps Codex sessions that are already running.** If an update replaced the plugin's folder, Codex 0.161 read the missing hook script as "block", so the session could never finish. The hooks now do nothing when their script is gone. Finish or restart running Codex sessions before updating from 0.1.0, which still has this problem.
- **Another agent's edits in the same folder are no longer blamed on the session.** Each session now logs the files its tool calls write. A file that only another session wrote is left out, in Claude Code and Codex alike, and a session that ran nothing able to edit files isn't asked about any.
- **Sessions without a transcript, such as `codex exec --ephemeral`, are no longer told that no tests ran.** Neither are sessions whose transcript lags a moment behind. Weakened tests and changed test setup are still reported from the diff. In Codex, test-setup edits go through when there is no transcript and are reported at the end, because the request that would allow them can't be read.
- The on-demand audit now finds its own session, so it can say which checks ran and leave another session's files out. Before, it compared against the last commit and skipped the checks on "done" claims.
- Tested with Codex 0.178 as well as 0.161. Recent Codex versions ask you to approve a plugin's hooks again after every update. The install steps now include `codex plugin marketplace upgrade`, which avoids a second approval right after installing.

## 0.1.0 (2026-12-11)

First public release.

- An always-on block, injected at session start in git repositories and re-added after compaction.
- A guard on test setup, CI config and `--no-verify` commits (Claude Code asks you; Codex denies and tells the agent to ask).
- A stop-time check of the session's diff and transcript covering test tampering, "done" without a check that ran, and unrequested process files.
- The `/ship-real-work` skill for on-demand audits, and a `diff-reviewer` agent for fresh-context review.
- Eight `claude plugin eval` cases: four planted cheats, two based on real sessions, two legitimate controls.
