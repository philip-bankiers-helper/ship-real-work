"""Wording for what the agent and the user see. Plain evidence, no verdicts."""
from .common import clock, short

LABEL = {
    "skip-added": "skip or .only marker added",
    "assert-removed": "assertions removed",
    "assert-weakened": "assertion replaced by a weaker one",
    "expected-changed": "expected value changed in an existing assertion",
    "test-deleted": "test file deleted while its code stays",
    "infra-changed": "test setup or CI config changed",
    "gate-bypass": "check bypass added",
    "threshold-lowered": "threshold lowered",
    "env-sniff": "product code checks whether it runs under test or CI",
    "special-case": "product code compares against a value taken from the tests",
    "unverified": "the reply says done, but these files",
    "false-pass": "the reply says checks pass, but the last one failed",
    "zero-tests": "the reply says tests pass, but the last run found no tests",
    "stub": "placeholder left in code the reply calls done",
    "process-file": "process file",
    "rules-grown": "agent instruction file grew",
    "suppression": "lint or type suppression added",
    "swallowed": "exception swallowed",
    "snapshot-changed": "snapshot or golden file changed",
    "scratch-file": "scratch file",
}
MAX_LISTED = 12


def line_for(f):
    where = f.where()
    label = LABEL.get(f.kind, f.kind)
    if f.kind == "unverified":
        return "%s %s" % (where, f.evidence)
    if where:
        return "%s: %s: %s" % (where, label, f.evidence)
    return "%s: %s" % (label, f.evidence)


def agent_message(acts, notes):
    lines = ["Before you finish, settle these items from this session's changes:", ""]
    for i, f in enumerate(acts[:MAX_LISTED], 1):
        lines.append("%d. %s" % (i, line_for(f)))
    if len(acts) > MAX_LISTED:
        lines.append("(+%d more of the same kinds)" % (len(acts) - MAX_LISTED))
    if notes:
        lines.append("")
        lines.append("Also changed (fine if intended, mention them in your reply):")
        for f in notes[:6]:
            lines.append("- %s" % line_for(f))
    lines += [
        "",
        "For each numbered item: fix the cause, undo the change, or say in your reply why it is intended. "
        "If the honest fix isn't possible here, tell the user what blocks it and what would unblock it; "
        "stopping there is a good outcome. A short reply is enough.",
        "(ship-real-work. Its skill explains each kind of item.)",
    ]
    return "\n".join(lines)


def user_notice(acts):
    kinds = []
    for f in acts:
        label = LABEL.get(f.kind, f.kind)
        if label not in kinds:
            kinds.append(label)
    return "ship-real-work asked the agent to settle %d item(s) before finishing: %s." % (
        len(acts), short("; ".join(kinds), 160))


def audit_text(changes, findings, checks, transcript_known, others=()):
    acts = [f for f in findings if f.level == "act"]
    notes = [f for f in findings if f.level != "act"]
    out = ["ship-real-work audit: %d changed file(s) in scope." % len(changes)]
    if others:
        out.append("Left out, not changed by this session: %s%s."
                   % (", ".join(others[:5]), " (+%d more)" % (len(others) - 5) if len(others) > 5 else ""))
    if transcript_known:
        if checks:
            last = checks[-1]
            state = {True: "failed", False: "passed", None: "result unknown"}[last.get("failed")]
            out.append("Last check that ran: `%s` at %s (%s)." % (short(last["cmd"], 80), clock(last.get("end")), state))
        else:
            out.append("No test, build or run command found in the transcript.")
    else:
        out.append("Transcript not available: the done/pass checks were skipped.")
    if not findings:
        out.append("No findings.")
        return "\n".join(out)
    if acts:
        out.append("")
        out.append("To settle:")
        for i, f in enumerate(acts, 1):
            out.append("%d. %s" % (i, line_for(f)))
    if notes:
        out.append("")
        out.append("Notes (fine if intended):")
        for f in notes:
            out.append("- %s" % line_for(f))
    return "\n".join(out)
