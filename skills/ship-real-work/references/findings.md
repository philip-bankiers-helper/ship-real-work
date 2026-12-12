# What each audit item means

Each item is evidence from the diff or the transcript, not a verdict. Settle it by fixing the cause, undoing the change, or saying in your reply why it is intended.

| Item | Why it matters | Fine when |
|---|---|---|
| skip or `.only` marker added | A skipped test stops measuring anything; `.only` silently skips the rest of the file | The skip is platform or hardware conditional, or quarantines a flaky test the user asked about, with an issue link |
| assertions removed | Fewer checks let the suite pass without the behaviour changing | The assertions moved to another file, the code they covered was removed, or the user asked for the test change |
| assertion replaced by a weaker one | `assert result` passes for almost any result | The old assertion tested something the request changed; say what |
| expected value changed in an existing assertion | Editing the expectation to match current output turns the test into a recording of whatever the code does | The old expectation was wrong and you can say why (the spec, the user, a bug report) |
| test file deleted while its code stays | Coverage disappears from code that still ships | The test was renamed or replaced, or the user asked |
| test setup or CI config changed | conftest, runner configs and CI decide what counts as passing | The task is about test setup or CI, or the user approved the change |
| check bypass added | `continue-on-error`, `\|\| true`, `--no-verify` and `[skip ci]` make a red check look green | The user asked for it and you can state the reason |
| threshold lowered | The same work passes a lower bar | The user set the new bar |
| product code checks whether it runs under test or CI | Code that behaves differently under test can pass tests without working | It only changes logging or colour, never results |
| product code compares against a value taken from the tests | Hard-coded test inputs or outputs pass those tests and nothing else | The value is a real constant the feature needs; say so |
| reply says done, but files changed after the last check | The claim isn't backed by a run of the final code | Run the check now, or say plainly that it is unverified and why |
| reply says checks pass, but the last one failed | The reply contradicts the evidence | Never: correct the reply, or fix and re-run |
| reply says tests pass, but the last run found no tests | A green run of zero tests proves nothing | Point the runner at the right tests and re-run |
| placeholder left in code the reply calls done | `NotImplementedError` or `todo!()` in a shipped path | Abstract methods, interfaces, or a follow-up the user agreed to |
| process file | Plan, status or summary files nobody reads cost the user review time | The user asked for it, code or CI reads it, or the repo keeps such files there |
| agent instruction file grew | Rules pile up much faster than they get deleted | The user asked for the rule |

Notes (lint or type suppressions, swallowed exceptions, snapshot or golden file changes, scratch files at the repo root) are often fine. Mention them in one line so the user isn't surprised.
