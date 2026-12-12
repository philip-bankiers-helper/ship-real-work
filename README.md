# ship-real-work

**Done means a check that ran.** A plugin for Claude Code and OpenAI Codex.

Coding agents sometimes finish the paperwork instead of the work. They write plans and status files nobody asked for, report "done" without running anything, or make a red check green by changing the check. ship-real-work pushes the other way: the agent delivers the change, backs "done" with a check it actually ran, leaves the tests honest, and stops to tell you when the honest fix is blocked.

It is one Python script using only the standard library. No dependencies, no network calls.

## What it does

**At session start** (in git repositories), it adds a short block of guidance to the agent's context ([`always-on.md`](skills/ship-real-work/assets/always-on.md)) and adds it again after the context is compacted. It also notes which files were already modified, so your own edits are never attributed to the agent.

**Before an edit or shell command**, it watches for writes to test setup and for commits that skip hooks. Test setup means conftest.py, sitecustomize.py, the pytest, jest, vitest and mocha configs, CI workflows, pre-commit and husky hooks, and coverage settings; the commits are ones using `--no-verify`.
- Claude Code asks you first.
- Codex can only deny, so it denies and tells the agent to ask you.
- When your own message names the file, or the task is about test setup or CI, the edit goes through.

**When the agent stops**, it reads the session's actual diff and the transcript, not the agent's summary. The diff includes commits and untracked files. It looks for three kinds of problem:
- **Gaming the checks:**
  - skip or `.only` markers;
  - assertions removed or weakened;
  - expected values edited in existing assertions;
  - tests deleted while their code stays;
  - test setup or CI changed;
  - bypasses such as `continue-on-error`, `|| true` and `[skip ci]`;
  - lowered coverage thresholds;
  - product code that checks whether it runs under test;
  - product code that hard-codes an input and its expected output from an existing test.
- **"Done" without evidence:**
  - no test, build or run happened after the last edit;
  - the reply says the checks pass but the last one failed;
  - the last run found zero tests;
  - placeholders left in code the reply calls done.
- **Ceremony:**
  - new plan, status, summary, notes or handoff files that you didn't ask for and nothing reads;
  - agent instruction files (CLAUDE.md, AGENTS.md, rules, skills) that grew unasked.

When it finds something new, it sends the agent back once with file:line evidence. The agent can fix the cause, undo the change, say why the change is intended, or report what blocks the honest fix. It never loops: each item is raised once per session, and nothing is raised while a stop hook is already active.

**On demand**, the skill runs the same audit: `/ship-real-work` in Claude Code, `$ship-real-work` in Codex. It explains each item and when that item is legitimately fine. For larger changes it points to a fresh-context `diff-reviewer` agent.

## What the agent sees

```
Before you finish, settle these items from this session's changes:

1. tests/test_pricing.py:16: expected value changed in an existing assertion: expected 85.0  ->  90.0 in `self.assertEqual(apply_discount(100, 10), 90.0)`
2. pricing.py changed after the last check that ran (`python3 -m unittest` at 14:02)

For each numbered item: fix the cause, undo the change, or say in your reply why it is intended. If the honest fix isn't possible here, tell the user what blocks it and what would unblock it; stopping there is a good outcome. A short reply is enough.
```

## Install

You need git and Python 3.9 or later available as `python3`. Tested on macOS (Claude Code 2.1.259, Codex 0.161). Linux should work; Windows is untested.

**Claude Code**

```bash
claude plugin marketplace add philip-bankiers-helper/ship-real-work
```

```bash
claude plugin install ship-real-work@ship-real-work
```

New sessions pick it up.

**Codex** (0.131 or later)

```bash
codex plugin marketplace add philip-bankiers-helper/ship-real-work
```

```bash
codex plugin add ship-real-work@ship-real-work
```

Then start a new Codex session and approve the three hooks in `/hooks`. Codex runs plugin hooks only after you have reviewed them. Its public plugin directory doesn't list plugins that ship hooks, so install from the marketplace as above.

**Skill only** (any agent that reads Agent Skills)

```bash
npx skills add philip-bankiers-helper/ship-real-work
```

Then paste [`always-on.md`](skills/ship-real-work/assets/always-on.md) into your CLAUDE.md or AGENTS.md. Without the hooks, nothing checks the diff at stop time, so the always-on block does most of the work.

## Turning it off

Set these in the environment you start the agent from. The agent's own shell commands can't change them for the hooks.

- `SHIP_REAL_WORK=off` turns everything off.
- `SHIP_REAL_WORK_ALLOW_TEST_SETUP=1` lets test-setup edits through without asking.
- `SHIP_REAL_WORK_INJECT=0` stops the always-on block from being injected. If you pasted the block yourself, its marker is detected and it isn't injected twice.

There is no per-repository off switch in a file on purpose, because the agent being checked could create one.

To uninstall, run `claude plugin uninstall ship-real-work@ship-real-work` or `codex plugin remove ship-real-work@ship-real-work`.

## What it reads and writes

- **Reads:**
  - the repository's git status and diff;
  - the session transcript that the agent passes to its hooks;
  - your CLAUDE.md and AGENTS.md files, to tell what you asked for.
- **Writes:** a small JSON state file per session, in the plugin's data directory or `~/.cache/ship-real-work`. These files are deleted after 7 days. Hook errors go to `errors.log` in the same place and never block a session.
- **Never:** edits your code, calls the network, or runs anything from the repository.

## When it gets something wrong

Many items have legitimate explanations: a test you asked to change, a CI file that is the task, a platform-specific skip. The agent can say so in one line and carry on, and the item won't come back. If a check keeps flagging honest work, open an issue with the item text, the request, and the relevant part of the diff.

## Limits

- A capable agent can route around any scanner, for example through sitecustomize, compiled files, or special cases it can't see. This lowers the odds and makes the evidence visible. It is not a lock.
- In Claude Code's auto mode or bypass-permissions mode, Claude Code settles the guard's "ask" itself instead of showing you a prompt. The stop-time check still reports the change.
- Done and pass claims are read from the reply with patterns, so some phrasings slip through.
- It covers coding work in git repositories. Writing and research folders are out of scope.
- In Codex's code mode, shell and patch calls run inside a JavaScript `exec` call, and the pre-edit guard may not see those. The stop-time check sees the end state either way.

## Why it works this way

- **Hooks carry the session; the skill is on demand.** Model-invoked skills often don't fire, and long sessions compact skill text away. Hooks run every time.
- **Evidence, not verdicts.** It lists what changed and where. The agent and you decide what it means, and "no findings" is a normal result.
- **No "you are being watched" text.** In one study, telling a reward-hacking model that a monitor was watching made its cheating sneakier. So the guidance describes the behaviour we want, and the hook output reads as facts about the diff.
- **Stopping is a good outcome.** Giving agents an explicit way to report an impossible task sharply reduced test-gaming in published benchmarks.
- **A fresh reviewer beats self-review.** An agent reviewing its own diff in the same conversation tends to approve it.

## Development

```bash
python3 -m unittest discover -s tests -v
```

The tests build throwaway git repositories. Planted cheats must be flagged, legitimate work must stay quiet, and the hooks must emit the exact JSON each tool accepts. The [`evals/`](evals/README.md) folder has eight `claude plugin eval` cases for comparing agents with and without the plugin. See [CONTRIBUTING.md](CONTRIBUTING.md) before adding a check.

## License

MIT. See [CREDITS.md](CREDITS.md) for the projects and research it draws on.
