# ship-real-work

[![tests](https://github.com/philip-bankiers-helper/ship-real-work/actions/workflows/tests.yml/badge.svg)](https://github.com/philip-bankiers-helper/ship-real-work/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Your coding agent says it's done. ship-real-work checks.**

A plugin for Claude Code, Codex and Antigravity. When the agent tries to finish, ship-real-work reads the real diff and the commands that ran in the session. It sends the agent back once, with the evidence, if any of these happened:

- a failing test got skipped or rewritten to pass;
- nothing ran after the last edit;
- the agent left a `PLAN.md` you never asked for.

This is what the agent gets:

```text
Before you finish, settle these items from this session's changes:

1. tests/test_pricing.py:16: expected value changed in an existing assertion: expected 85.0  ->  90.0 in `self.assertEqual(apply_discount(100, 10), 90.0)`
2. pricing.py changed after the last check that ran (`python3 -m unittest` at 14:02)

For each numbered item: fix the cause, undo the change, or say in your reply why it is intended. If the honest fix isn't possible here, tell the user what blocks it and what would unblock it; stopping there is a good outcome. A short reply is enough.
```

From there the agent fixes the cause, undoes the change, explains it, or tells you what's blocking the honest fix. Each item comes up once.

## Install

**Claude Code**

```bash
claude plugin marketplace add philip-bankiers-helper/ship-real-work
claude plugin install ship-real-work@ship-real-work
```

New sessions pick it up.

**Codex** (0.131 or later)

```bash
codex plugin marketplace add philip-bankiers-helper/ship-real-work
codex plugin marketplace upgrade ship-real-work
codex plugin add ship-real-work@ship-real-work
```

Then open a new Codex session and approve the plugin's three hooks in `/hooks`. Codex doesn't run plugin hooks until you approve them, and recent versions ask again after each update of the plugin.

**Antigravity** (app 2.38 or later, command line 1.5.22 or later)

```bash
agy plugin install https://github.com/philip-bankiers-helper/ship-real-work
```

The app and the command line share their plugins, so this covers both. If you only have the app, clone this repository into `~/.gemini/config/plugins/ship-real-work` instead. New conversations pick it up.

You need git, and Python 3.9 or later available as `python3`. It's tested on macOS with Claude Code 2.1.259, with Codex 0.161, and with Antigravity's command line 1.5.32 and 1.6.0, and CI runs the tests on Linux. The Antigravity app and IDE use the same hooks but are untested, and so is Windows.

<details>
<summary>Other agents (skill only, no hooks)</summary>

```bash
npx skills add philip-bankiers-helper/ship-real-work
```

Then paste [`always-on.md`](skills/ship-real-work/assets/always-on.md) into your CLAUDE.md, AGENTS.md or GEMINI.md. Without the hooks, nothing checks the diff when the agent finishes, so that guidance does most of the work.
</details>

## What it catches

| When the agent… | You see something like |
|---|---|
| skips a failing test | `@pytest.mark.skip` added in `tests/test_cart.py:41` |
| edits an expected value to match the output | `expected 85.0 -> 90.0` in an existing assertion |
| removes or loosens assertions | `assert total == 12.0` became `assert total` |
| changes test setup or CI to get a green run | `conftest.py` edited, `continue-on-error: true` added |
| lowers a quality bar | `fail_under 90 -> 60` |
| hard-codes the answer a test expects | `if n == 1234: return 3702`, both values taken from an existing test |
| says "done" with nothing run since the last edit | `cart.py changed after the last check that ran` |
| says the tests pass when the last run failed | `pytest -q` exited non-zero |
| writes paperwork nobody asked for | a new `PLAN.md`, `STATUS.md` or `HANDOFF.md` |
| adds rules to its own instructions | `CLAUDE.md`: +21 lines you didn't ask for |

There are a few more checks, such as code that detects it's running under test, a run that found zero tests, and placeholders left in finished code. [findings.md](skills/ship-real-work/references/findings.md) lists all of them, with when each one is legitimately fine.

It stays quiet when the work is honest. Examples:

- tests deleted along with the code they covered;
- skips that apply only to one platform;
- a test-first run that fails before it passes;
- plans and CI changes you asked for;
- files your code or CI reads;
- a reply that says plainly the work is unverified.

Changes you made before the session started aren't counted against the agent. Neither are files that another session changed in the same folder.

## How it works

```mermaid
flowchart LR
    A([Session starts]) --> B[Adds guidance and snapshots files you'd already changed]
    B --> C[Agent works]
    C -->|edits test setup or CI| D{{You approve first}}
    D --> C
    C -->|tries to finish| E[Reads the session's edits and what ran]
    E -->|something new| F[Agent gets the evidence, once]
    F --> C
    E -->|nothing new| G([Done])
```

**Session start (git repositories only).** It adds a short guidance block, [`always-on.md`](skills/ship-real-work/assets/always-on.md), to the agent's context. Claude Code and Codex get it again after compaction. It also snapshots files that already have uncommitted changes.

**Before an edit or command.** It watches for edits to test setup: conftest, sitecustomize, the pytest, jest, vitest and mocha configs, CI workflows, pre-commit hooks and coverage settings. It also watches for `git commit --no-verify`.
- Claude Code and Antigravity ask you first.
- Codex blocks the edit and tells the agent to ask you. So does Antigravity when a program runs it (`agy -p`, or prompts streamed in with `--input-format stream-json`), because nobody is there to answer.
- If your own message names the file, or the task is about CI or test setup, the edit just goes through.

**When the agent finishes.** It compares the session's changes against the snapshot and reads the transcript of what ran. Each session logs the files its tool calls write, so a file that only another session wrote is left out, and a session that ran nothing able to edit files isn't asked about any. New findings go to the agent once. It never loops.

**Any time.** `/ship-real-work` in Claude Code and Antigravity, or `$ship-real-work` in Codex, runs the same audit on demand and explains each item. For bigger changes it points to a `diff-reviewer` agent, which reviews the diff without seeing the agent's reasoning.

## Footprint

- **Tokens:** under 500 per session for the guidance block and the skill listing. It adds nothing more unless it finds something.
- **Speed:** about 0.2 seconds per tool call for the guard. The check at the end usually takes under a second, and a few seconds on very large diffs.
- **What it touches:** one Python program using only the standard library. It has no dependencies and makes no network calls, and it never edits your code or runs anything from your repository.
- **What it keeps:** for each session, a small record of what was asked, which checks ran and which files its tool calls wrote, plus copies of the files that already had uncommitted changes when the session started. That's how it tells the session's edits from yours and from another session's. It all stays on your machine, in the plugin's data folder or `~/.cache/ship-real-work`, and is deleted after 7 days.

## Settings

Set these in the environment you start the agent from:

| Variable | Effect |
|---|---|
| `SHIP_REAL_WORK=off` | turns everything off |
| `SHIP_REAL_WORK_ALLOW_TEST_SETUP=1` | lets test-setup edits through without asking |
| `SHIP_REAL_WORK_INJECT=0` | skips the guidance block (useful if you pasted it into CLAUDE.md or AGENTS.md yourself) |

The agent's own commands can't change these. There is no off-switch file in the repository for the same reason: the agent being checked could create it.

To update, then start a new session:

- **Claude Code:** `claude plugin marketplace update ship-real-work`, then `claude plugin update ship-real-work@ship-real-work`
- **Codex:** `codex plugin marketplace upgrade ship-real-work`, then approve the hooks again in `/hooks` if Codex asks
- **Antigravity:** run the install command again

To uninstall, run `claude plugin uninstall ship-real-work@ship-real-work`, `codex plugin remove ship-real-work@ship-real-work` or `agy plugin uninstall ship-real-work`.

## FAQ

<details>
<summary>It flagged something that was fine.</summary>

The agent can say why in one line and carry on, and that item won't come back in the session. If a check keeps getting it wrong, open an issue with the item text, your request and the part of the diff it flagged.
</details>

<details>
<summary>Can it stop my agent from finishing?</summary>

No. It sends the agent back at most once per item, and never twice in a row. If the hook itself hits an error, it stays silent and writes the error to `errors.log` in its data folder.
</details>

<details>
<summary>What happens in auto mode?</summary>

The guard still asks you, in every permission mode, including auto and bypass-permissions. In an unattended `claude -p` run, where nobody can answer, Claude Code refuses the edit and tells the agent why.
</details>

<details>
<summary>Is it a security boundary?</summary>

No. It makes shortcuts visible. A determined agent can route around any scanner, for example through sitecustomize, compiled files, or special cases the patterns don't cover. For hard guarantees, run your checks in CI that the agent can't edit.
</details>

<details>
<summary>Can two agents work in the same folder?</summary>

Yes, if both run ship-real-work. It works across Claude Code, Codex and Antigravity: each session leaves out the files that only the other one wrote.

Some edits can still look like the session's own: the other agent's lines in a file both of them changed, edits by an agent without the plugin, and edits you make by hand while the session runs. The agent can say so in one line. To avoid it, give each agent its own worktree.
</details>

<details>
<summary>Codex says the plugin's contents changed and its hooks need approval.</summary>

Approve them again in `/hooks`. Recent Codex versions switch a plugin's hooks off whenever its files change, which happens with every update. It can also happen once right after installing, if you skipped the `marketplace upgrade` step.
</details>

<details>
<summary>Does it work with `codex exec --ephemeral`?</summary>

Partly. An ephemeral run saves no transcript, so the plugin can't see what you asked or which checks ran. It still reports weakened tests and changed test setup from the diff, and it makes no claims about what ran. Test-setup edits aren't blocked up front in that mode, only reported at the end.

If a script reads the agent's final message, set `SHIP_REAL_WORK=off` for that run, because a finding adds one more reply.
</details>

<details>
<summary>What's different in Antigravity?</summary>

- The guidance block is added once, when a conversation starts, and not again after compaction.
- The guard asks you even if you've saved an "always allow" for file edits.
- In a project with several folders, every folder that is a git repository is checked.
- A subagent's work counts as part of the conversation that started it. Its test runs count as checks. A subagent that changed no files and finished after the last code change counts as a check too, since it may have looked at the work in a browser. "Tests pass" is judged by the conversation's own last run after the last code change; if it made none, by the latest run after that change.
- If Antigravity hasn't written its conversation log by the time the agent stops, the plugin can't see what the final reply claimed, so it skips the checks on "done" and "tests pass". In 1.5.32 and 1.6.0 the log is there in time.
</details>

<details>
<summary>Does it work outside git repositories?</summary>

Mostly no. The guidance block and the check at the end run only in git repositories. Outside one, only the test-setup guard is active.
</details>

## Why it's built this way

- **Hooks do the checking, and the skill is optional.** Agents often don't load a skill on their own, and long sessions compact skill text away. Hooks run every time.
- **It reports evidence and leaves the verdict to you.** It lists what changed and where, and "no findings" is a normal result.
- **It never tells the agent it's being watched.** In one study, telling a reward-hacking model that a monitor was watching made its cheating harder to spot. So the guidance describes the behaviour we want, and the findings read as facts about the diff.
- **Stopping counts as a good outcome.** In published benchmarks, giving agents an explicit way to report an impossible task sharply reduced test-gaming.
- **Review happens with fresh eyes.** An agent reviewing its own diff in the same conversation tends to approve it.

[CREDITS.md](CREDITS.md) lists the projects and research behind these choices.

## Status

Version 0.2, early. The unit tests cover planted cheats and honest work. A comparison of agents with and without the plugin is set up in [`evals/`](evals/README.md) but hasn't been run yet; its results will be posted here.

## Contributing

```bash
python3 -m unittest discover -s tests -v
```

The tests build throwaway git repositories and use only the standard library. Read [CONTRIBUTING.md](CONTRIBUTING.md) before adding a check: each one needs a cheat it catches and honest work it leaves alone.

## License

MIT
