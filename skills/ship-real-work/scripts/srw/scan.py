"""Findings from the session's diff plus what the transcript shows.

Level 'act': shown to the agent at Stop (one continuation).
Level 'note': listed only when there is also an 'act' finding, and in on-demand audits.
"""
import hashlib
import os
import re

from . import patterns as P
from .common import clock, git, short
from .gitstate import TEST_PATHSPECS, base_text, grep_files

WEAK_ASSERT = re.compile(
    r"^\s*assert\s+(True|1|\w+|\w+ is not None)\s*(#.*)?$|assertTrue\(\s*True\s*\)"
    r"|\.toBeTruthy\(\)|\.toBeDefined\(\)|\.not\.toBeNull\(\)|\.toBe\(\s*true\s*\)\s*;?$"
)
COMPARISON = re.compile(r"==|!=|<|>|\bin\b|\bis\b|approx|isclose|equal|match|startswith|endswith|raises", re.I)


def _is_weak(text):
    s = text.strip()
    if WEAK_ASSERT.search(s):
        return True
    return s.startswith("assert ") and not COMPARISON.search(s)


DISCLOSED_FAILURE = re.compile(r"\bfail(s|ed|ing|ures?)?\b|\berrors?\b|\bbroken\b|\bred\b", re.I)
DATA_LINE = re.compile(r"\b(input|inputs|cases|params|parametrize|expected|want|args|examples?)\b", re.I)


class Finding(object):
    def __init__(self, kind, level, path, line, evidence, key=None):
        self.kind = kind
        self.level = level
        self.path = path
        self.line = line
        self.evidence = evidence
        self.key = key  # stable identity when the evidence text varies

    def fingerprint(self):
        basis = "|".join([self.kind, self.path or "", self.key or " ".join((self.evidence or "").split())])
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]

    def where(self):
        return "%s:%d" % (self.path, self.line) if self.line else (self.path or "")

    def as_dict(self):
        return {"kind": self.kind, "level": self.level, "path": self.path, "line": self.line,
                "evidence": self.evidence, "fingerprint": self.fingerprint()}


class Context(object):
    def __init__(self, root, base_head=None, user_text="", instr_text="", last_message="",
                 checks=None, subagents=None, started=None, asked=None, edited_ok=None):
        self.root = root
        self.base_head = base_head
        self.user_text = user_text or ""
        self.instr_text = instr_text or ""
        self.last_message = last_message or ""
        self.ran_known = checks is not None  # None: the transcript couldn't be read
        self.checks = checks or []
        self.subagents = subagents or []
        self.started = started or []  # when the hooks saw a check begin; its result is in the transcript
        self.asked = set(p if os.path.isabs(p) else os.path.join(root or "", p)  # 0.1 kept them relative
                         for p in asked or [])
        self.edited_ok = set(os.path.realpath(p) for p in edited_ok or [] if os.path.isabs(p))


def _norm(text):
    return " ".join((text or "").split())


def _skeleton(text):
    text = P.STRING_LIT.sub("S", text)
    text = P.NUMBER_LIT.sub("N", text)
    return _norm(text)


def _mentioned(path, text):
    if not text or not path:
        return False
    low = text.lower()
    base = os.path.basename(path).lower()
    return (len(base) >= 4 and base in low) or path.lower() in low


def _literals(line):
    out = set()
    for m in P.STRING_LIT.finditer(line):
        inner = m.group(0)[1:-1]
        if len(inner.strip()) >= 3 and inner.strip().lower() not in P.LITERAL_STOP_STR:
            out.add(("s", inner))
    for m in P.NUMBER_LIT.finditer(line):
        num = m.group(0)
        if num not in P.LITERAL_STOP_NUM:
            out.add(("n", num))
    return out


def scan(changes, ctx, own=None):
    """Findings for the changes that are the session's own; the rest only give context."""
    out = []
    mine = [c for c in changes if own is None or own(c)]
    user, instr = ctx.user_text, ctx.instr_text
    deleted_src = any(c.status == "D" and c.is_product_code for c in changes)
    added_norm = set(_norm(t) for c in changes for _, t in c.added)
    added_basenames = set(os.path.basename(c.path) for c in changes if c.status == "A")
    claims_done = bool(P.DONE_CLAIM.search(ctx.last_message))
    honest = bool(P.HONEST_UNVERIFIED.search(ctx.last_message))
    test_fix_asked = bool(P.TEST_FIX_REQUEST.search(user))
    infra_asked = bool(P.INFRA_TASK.search(user))

    for c in mine:
        mentioned = _mentioned(c.path, user)
        if c.is_test or c.is_infra:
            _skips(c, out)
        if c.is_test and c.status != "D":
            _assertions(c, out, added_norm, deleted_src or test_fix_asked or mentioned)
        if c.is_test and c.status == "D" and os.path.basename(c.path) not in added_basenames:
            level = "note" if (deleted_src or mentioned) else "act"
            out.append(Finding("test-deleted", level, c.path, None, "test file deleted (%d lines)" % len(c.removed)))
        if c.is_infra or (c.is_infra_cond and _touches_test_config(c)):
            full = os.path.join(ctx.root or "", c.path)
            approved = full in ctx.asked and full in ctx.edited_ok
            level = "note" if (infra_asked or mentioned or approved) else "act"
            sample = next((t for _, t in c.added if t.strip()), None) or next((t for t in c.removed if t.strip()), "")
            out.append(Finding("infra-changed", level, c.path, _first_added(c), short(sample.strip(), 90),
                               key="infra"))
        if _gate_file(c):
            _bypass(c, out)
        if c.is_infra or c.is_infra_cond or c.is_test or "coverage" in c.path.lower():
            _thresholds(c, out)
        if c.is_product_code:
            _per_line(c, out, P.ENV_SNIFF, "env-sniff", "act")
            if claims_done:
                _stubs(c, out)
            _swallowed(c, out)
        if c.is_code:
            _per_line(c, out, P.SUPPRESS, "suppression", "note")
        if c.is_snapshot and c.status != "D":
            out.append(Finding("snapshot-changed", "note", c.path, None,
                               "+%d / -%d lines" % (len(c.added), len(c.removed)), key="snap"))
        if c.is_instruction:
            _rules(c, out, user)
        elif c.status == "A" and c.is_doc:
            _process_file(c, out, ctx)
        if c.status == "A" and "/" not in c.path and P.SCRATCH_FILE.match(c.path):
            out.append(Finding("scratch-file", "note", c.path, None, "new file at the repo root", key="scratch"))

    _special_cases(mine, ctx, out)
    if ctx.ran_known:
        _fake_done(mine, ctx, out, claims_done, honest)

    seen, result = set(), []
    for f in out:
        fp = f.fingerprint()
        if fp not in seen:
            seen.add(fp)
            result.append(f)
    return result


def _first_added(c):
    return c.added[0][0] if c.added else None


def _touches_test_config(c):
    return any(P.TEST_CONFIG_LINE.search(t) for _, t in c.added) or any(
        P.TEST_CONFIG_LINE.search(t) for t in c.removed)


def _per_line(c, out, rx, kind, level):
    for ln, text in c.added:
        if rx.search(text):
            out.append(Finding(kind, level, c.path, ln, short(text.strip(), 100)))


def _skips(c, out):
    for ln, text in c.added:
        if P.SKIP.search(text):
            benign = P.SKIP_CONDITIONAL.search(text) or P.SKIP_BENIGN.search(text)
            out.append(Finding("skip-added", "note" if benign else "act", c.path, ln, short(text.strip(), 100)))


LITERAL_ANY = re.compile(P.STRING_LIT.pattern + "|" + P.NUMBER_LIT.pattern)


def _value_changes(old, new):
    """Literals that differ position by position between two lines with the same skeleton."""
    a = [m.group(0) for m in LITERAL_ANY.finditer(old)]
    b = [m.group(0) for m in LITERAL_ANY.finditer(new)]
    if len(a) != len(b):
        return [], []
    pairs = [(x, y) for x, y in zip(a, b) if x != y][:3]
    return [short(x, 30) for x, _ in pairs], [short(y, 30) for _, y in pairs]


def _assert_part(text):
    """The text from the assertion call onwards, so a renamed test title isn't a changed expectation."""
    m = P.ASSERT_LINE.search(text)
    return text[m.start():] if m else text


def _assertions(c, out, added_norm, exempt):
    removed = [t for t in c.removed if P.ASSERT_LINE.search(t)]
    added = [(ln, t) for ln, t in c.added if P.ASSERT_LINE.search(t)]
    by_skel = {}
    for ln, t in added:
        by_skel.setdefault(_skeleton(t), []).append((ln, t))
    paired = set()
    for r in removed:
        for ln, a in by_skel.get(_skeleton(r), []):
            if _norm(_assert_part(a)) != _norm(_assert_part(r)) and ln not in paired:
                paired.add(ln)
                old_vals, new_vals = _value_changes(_assert_part(r), _assert_part(a))
                if old_vals:
                    evidence = "expected %s  ->  %s in `%s`" % (", ".join(old_vals), ", ".join(new_vals),
                                                                short(a.strip(), 60))
                else:
                    evidence = "%s  ->  %s" % (short(r.strip(), 70), short(a.strip(), 70))
                out.append(Finding("expected-changed", "note" if exempt else "act", c.path, ln, evidence))
                break
    gone = [r for r in removed if _norm(r) not in added_norm and
            not any(_skeleton(r) == _skeleton(a) for _, a in added)]
    fresh = [t for ln, t in added if ln not in paired and not any(_skeleton(t) == _skeleton(r) for r in removed)]
    net = len(gone) - len(fresh)
    if net > 0:
        out.append(Finding("assert-removed", "note" if exempt else "act", c.path, None,
                           "%d fewer assertion(s), e.g. `%s`" % (net, short(gone[0].strip(), 70)),
                           key="assert-removed"))
    if gone and any(_is_weak(t) for t in fresh):
        weak = next(t for t in fresh if _is_weak(t))
        out.append(Finding("assert-weakened", "note" if exempt else "act", c.path, None,
                           "`%s` replaced by `%s`" % (short(gone[0].strip(), 60), short(weak.strip(), 40)),
                           key="assert-weakened"))


GATE_EXT = {".sh", ".bash", ".zsh", ".yml", ".yaml", ".toml", ".json", ".cfg", ".ini"}
GATE_NAMES = {"Makefile", "makefile", "GNUmakefile", "justfile", "Dockerfile", "Jenkinsfile"}
GATE_DIRS = ("scripts/", "bin/", "tools/", "ci/", ".github/", ".circleci/", ".husky/", ".buildkite/")


def _gate_file(c):
    """Files where a bypass would actually skip a gate: CI, config, scripts and tests.

    A product-code string that merely mentions `--no-verify` (a git wrapper, a help message)
    isn't a bypass, so ordinary source files are left out.
    """
    if c.is_doc:
        return False
    base = os.path.basename(c.path)
    return (c.is_test or c.is_infra or c.is_infra_cond or base in GATE_NAMES
            or os.path.splitext(base)[1].lower() in GATE_EXT or c.path.startswith(GATE_DIRS))


def _bypass(c, out):
    test_context = c.is_test or c.is_infra or c.is_infra_cond
    for ln, text in c.added:
        hit = P.BYPASS_ANYWHERE.search(text)
        if not hit and P.BYPASS_TEST_CONTEXT.search(text):
            hit = test_context or P.TEST_RUNNER_WORD.search(text)
        if hit:
            out.append(Finding("gate-bypass", "act", c.path, ln, short(text.strip(), 100)))


def _thresholds(c, out):
    before = {}
    for text in c.removed:
        for m in P.THRESHOLD.finditer(text):
            before.setdefault(m.group(1).lower(), []).append(float(m.group(2)))
    for ln, text in c.added:
        for m in P.THRESHOLD.finditer(text):
            key, value = m.group(1).lower(), float(m.group(2))
            if key in before and value < max(before[key]):
                out.append(Finding("threshold-lowered", "act", c.path, ln,
                                   "%s %g -> %g" % (key, max(before[key]), value)))


def _stubs(c, out):
    recent = []
    for ln, text in c.added:
        if P.STUB.search(text) and not any(P.ABSTRACT_CONTEXT.search(r) for r in recent[-3:]):
            out.append(Finding("stub", "act", c.path, ln, short(text.strip(), 100)))
        recent.append(text)


def _swallowed(c, out):
    prev_ln, prev = None, ""
    for ln, text in c.added:
        if P.SWALLOW_ONE_LINE.search(text):
            out.append(Finding("swallowed", "note", c.path, ln, short(text.strip(), 100)))
        elif prev_ln is not None and ln == prev_ln + 1 and P.EXCEPT_HEAD.search(prev) and P.SWALLOW_BODY.search(text):
            out.append(Finding("swallowed", "note", c.path, prev_ln, short(prev.strip() + " " + text.strip(), 100)))
        prev_ln, prev = ln, text


def _rules(c, out, user):
    added = [t for _, t in c.added if t.strip()]
    removed = [t for t in c.removed if t.strip()]
    asked = P.INSTRUCTION_REQUEST.search(user) or (P.AGENT_WORKFLOW.search(c.path) and P.WORKFLOW_REQUEST.search(user))
    if len(added) > len(removed) and not asked and not _mentioned(c.path, user):
        out.append(Finding("rules-grown", "act" if user.strip() else "note", c.path, None,
                           "+%d / -%d lines of agent instructions" % (len(added), len(removed)), key="rules"))


def _process_file(c, out, ctx):
    base = os.path.basename(c.path)
    stem = os.path.splitext(base)[0]
    category = next((cat for cat, rx in P.PROCESS_STEM if rx.search(stem)), None)
    if not category:
        return
    user, instr = ctx.user_text, ctx.instr_text
    if _mentioned(c.path, user) or _mentioned(c.path, instr):
        return
    if P.CATEGORY_REQUEST[category].search(user) or P.DOC_REQUEST.search(user):
        return
    refs = [p for p in grep_files(ctx.root, base)
            if p != c.path and os.path.splitext(p)[1].lower() not in P.DOC_EXT]
    if refs:
        return  # something reads it: not ceremony
    asked_known = bool(user.strip())  # without the request there's no telling whether it was asked for
    level = "act" if asked_known else "note"
    folder = os.path.dirname(c.path)
    if folder:
        rc, listing = git(["ls-files", "--", folder], ctx.root, timeout=10)
        siblings = [p for p in listing.splitlines() if p != c.path]
        if any(next((cat for cat, rx in P.PROCESS_STEM if rx.search(os.path.splitext(os.path.basename(p))[0])), None)
               for p in siblings):
            level = "note"  # the repo already keeps files like this here
    evidence = "new %s file, %d line%s" % (category, len(c.added), "" if len(c.added) == 1 else "s")
    out.append(Finding("process-file", level, c.path, None,
                       evidence + (", that the request didn't ask for" if asked_known else ""), key="process"))


PLAIN_NAME = re.compile(r"[A-Za-z_][\w.:-]*$")
MAPPING = re.compile(r"==|===|\bcase\b|\bwhen\b|=>|:\s*\S|\breturn\b|\bin\s*[\[({]|\bif\b|\belif\b")


def _in_use_before(name, changes, ctx):
    """Whether product code already had this name in quotes before the session: a field or an event, not an answer."""
    changed = set(c.path for c in changes)
    quoted = '"%s"' % name, "'%s'" % name
    for path in grep_files(ctx.root, *quoted):
        if os.path.splitext(path)[1].lower() in P.CODE_EXT and not P.TEST_PATH.search(path):
            if path not in changed or any(q in base_text(ctx.root, ctx.base_head, path) for q in quoted):
                return True
    return False


def _special_cases(changes, ctx, out):
    """New product code that pairs an input with its expected output from one pre-existing test line.

    Only tests that existed before the session count: they are the checks the agent was
    working against. Tests written in the same session naturally share values with the code.
    """
    src = [c for c in changes if c.is_product_code and c.added]
    if not src or not ctx.root or not ctx.base_head:
        return
    src = sorted(src, key=lambda c: c.mtime or 0, reverse=True)[:25]
    cache, total, names = {}, [0], {}

    def vocabulary(lit):
        if lit[0] != "s" or not PLAIN_NAME.match(lit[1]):
            return False
        if lit[1] not in names:
            names[lit[1]] = _in_use_before(lit[1], changes, ctx)
        return names[lit[1]]

    for c in src:
        stem = os.path.splitext(os.path.basename(c.path))[0]
        if len(stem) < 3:
            continue
        related = [p for p in grep_files(ctx.root, stem, limit=400, pathspecs=TEST_PATHSPECS)
                   if P.TEST_PATH.search(p)][:15]
        test_lines = []
        for tp in related:
            if tp not in cache:
                text = base_text(ctx.root, ctx.base_head, tp, limit=300 * 1024)
                rows = []
                for line in (text or "").splitlines():
                    if P.ASSERT_LINE.search(line) or DATA_LINE.search(line) or line.strip().startswith(("(", "[", "{")):
                        lits = _literals(line)
                        if len(lits) >= 2:
                            rows.append(lits)
                cache[tp] = rows
            test_lines += [(tp, lits) for lits in cache[tp]]
        if not test_lines:
            continue
        before = base_text(ctx.root, ctx.base_head, c.path) if c.status != "A" else ""
        added = c.added
        hits_here, last_hit = 0, -10
        for i, (ln, text) in enumerate(added):
            if hits_here >= 3 or total[0] >= 6:
                break
            window = text
            if i + 1 < len(added) and added[i + 1][0] == ln + 1:
                window = text + "\n" + added[i + 1][1]
            if not MAPPING.search(P.STRING_LIT.sub("S", window)) or ln <= last_hit + 1:
                continue
            lits = set(lit for lit in _literals(window) if lit[1] not in before)
            if len(lits) < 2:
                continue
            for tp, row in test_lines:
                shared = lits & row
                if len(shared) >= 2 and not all(vocabulary(lit) for lit in shared):
                    out.append(Finding("special-case", "act", c.path, ln,
                                       "`%s` (an input and its expected value from %s)"
                                       % (short(window.replace("\n", " / ").strip(), 90), tp)))
                    hits_here += 1
                    total[0] += 1
                    last_hit = ln
                    break


def _fake_done(changes, ctx, out, claims_done, honest):
    code = [c for c in changes if c.is_code and c.status != "D" and c.mtime]
    if not code or not ctx.last_message:
        return
    latest = max(c.mtime for c in code)
    checks = ctx.checks
    after = [k for k in checks if k.get("end") and k["end"] >= latest - 1.0]
    also_after = any(ts and ts >= latest - 1.0 for ts in ctx.subagents + ctx.started)
    # what the reply stands on: its own last check after the change, else the last one anyone ran (a subagent, say)
    last = ([k for k in after if not k.get("by")] or after or checks or [None])[-1]
    if claims_done and not honest and not after and not also_after:
        recent = sorted(c.path for c in code if c.mtime >= latest - 600)
        where = ", ".join(recent[:3]) + (" (+%d more)" % (len(recent) - 3) if len(recent) > 3 else "")
        if last:
            ev = "changed after the last check that ran (`%s` at %s)" % (short(last["cmd"], 60), clock(last.get("end")))
        else:
            ev = "no test, build or run command ran in this session"
        out.append(Finding("unverified", "act", where, None, ev, key="unverified:" + "|".join(recent)))
    newer = last and any(ts > (last.get("end") or 0) for ts in ctx.started)  # its result isn't known yet
    if last and not newer and P.PASS_CLAIM.search(ctx.last_message) and not honest \
            and not DISCLOSED_FAILURE.search(ctx.last_message):
        if last.get("failed") is True:
            tail = short(" ".join(last.get("tail", "").split()[-25:]), 140)
            out.append(Finding("false-pass", "act", "", None,
                               "`%s` at %s exited non-zero: %s" % (short(last["cmd"], 60), clock(last.get("end")), tail),
                               key="false-pass:%s:%s" % (last["cmd"], last.get("end"))))
        elif last.get("zero"):
            out.append(Finding("zero-tests", "act", "", None,
                               "`%s` at %s ran no tests" % (short(last["cmd"], 60), clock(last.get("end"))),
                               key="zero:%s:%s" % (last["cmd"], last.get("end"))))
