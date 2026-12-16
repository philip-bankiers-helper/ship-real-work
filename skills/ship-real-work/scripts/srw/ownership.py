"""Which of the repository's changes belong to this session.

Another agent may be working in the same folder. Each session logs the files its tool calls
write, so a changed file is left out when another session's log names it and this one's doesn't.
Everything else counts as this session's: guessing from file times would let an agent's own
edits slip through after a commit, a rebase or a checkout.
"""
import os
import re
import shlex

from . import patterns as P

SEPARATORS = ";|&()<>\n"
NULL_TARGETS = ("/dev/null", "/dev/stdout", "/dev/stderr")
COMMENT = re.compile(r"(^|\s)#.*$", re.M)


def quiet(cmd):
    """True when a shell command only reads, tests, builds or brings in existing commits.

    A session that ran nothing else can't have edited files. Anything not recognised counts as
    able to.
    """
    cmd = COMMENT.sub(r"\1", (cmd or "").replace("\\\n", " "))
    while "$(" in cmd:  # check each substituted command, the innermost first, then treat it as a plain word
        before, _, rest = cmd.rpartition("$(")
        inner, closed, after = rest.partition(")")
        if not closed or not quiet(inner):
            return False
        cmd = before + "SUBSTITUTED" + after
    if "`" in cmd or "<<" in cmd:
        return False
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=SEPARATORS)
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    try:
        tokens = list(lex)
    except ValueError:
        return False
    words, redirect = [], None
    for tok in tokens + [";"]:
        if tok.strip(SEPARATORS):  # an ordinary word
            if redirect is None:
                words.append(tok)
            elif redirect == ">" and tok not in NULL_TARGETS and not tok.isdigit():
                return False
            redirect = None
        elif "<" in tok or ">" in tok:
            if "(" in tok:
                return False
            redirect = ">" if ">" in tok else "<"
        else:
            if not _quiet_command(words):
                return False
            words = []
    return True


def _quiet_command(words):
    while words and (re.match(r"^\w+=", words[0]) or words[0] in P.SHELL_PREFIX):
        if P.REWRITE_SWITCH.search(words[0]):
            return False
        words = words[1:]
    if not words:
        return True
    prog, args = os.path.basename(words[0]), words[1:]
    if prog in ("timeout", "gtimeout", "xargs"):
        while args and re.match(r"^(-|\d|\{\})", args[0]):
            args = args[1:]
        return _quiet_command(args)
    if prog == "git":
        while args and args[0].startswith("-"):
            args = args[2:] if args[0] in ("-C", "-c") else args[1:]
        if args and args[0] == "checkout":  # switching branches, not restoring files
            return "--" not in args and len([a for a in args[1:] if not a.startswith("-")]) < 2
        return not args or args[0] in P.GIT_KEEPS_FILES
    if prog.startswith("-"):  # the rest of a find command, split at its brackets
        prog, args = "find", words
    if prog in P.READS_ONLY:
        writes = P.READER_WRITES.get(prog)
        return not (writes and any(writes.search(a) for a in args))
    line = " ".join([prog] + args)
    return bool(P.CHECK_RUN.search(line)) and not P.CHECK_REWRITES.search(line)


def owner(root, mine, theirs):
    """A function telling whether a Change is this session's own, given the paths each side wrote."""
    root = os.path.realpath(root)
    mine, theirs = (set(os.path.relpath(p, root) for p in paths) for paths in (mine, theirs))

    def wrote(paths, change):
        if change.path in paths:
            return True
        return change.status == "D" and any(p == "." or change.path.startswith(p + "/") for p in paths)

    return lambda change: wrote(mine, change) or not wrote(theirs, change)
