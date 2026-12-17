"""Antigravity: documented payloads, run through the commands in the real hooks.json.

https://antigravity.google/docs/hooks describes the payloads and replies.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest import mock

from test_ship_real_work import (Agent, CALC_SRC, CALC_TEST, FIXED, ROOT, RUN_TESTS, SANDBOX, SCRIPTS, SKIPPED,
                                 calc_repo, read)
from srw import antigravity  # test_ship_real_work put its folder on the path

HOOKS = json.loads(read("hooks.json"))["ship-real-work"]
MARKER = "ship-real-work:always-on"


class Agy(object):
    """One conversation: real hooks fire around real file changes, and the log is written live or after the agent stops."""

    def __init__(self, repo, request="scale() is wrong for big numbers, fix it", folders=None, parent=None, live=True,
                 **base):
        self.repo, self.live, self.steps, self.waiting, self.reports_results = repo, live, 0, [], True
        self.flags = []  # what `agy` was started with
        me = uuid.uuid4().hex
        folders = [repo.dir] if folders is None else folders
        self.base = {
            "conversationId": me, "rootConversationId": parent.base["conversationId"] if parent else me,
            "workspacePaths": folders, "cwd": folders[0] if folders else "", "modelName": "gemini-4-neon",
            "transcriptPath": os.path.join(tempfile.mkdtemp(), "transcript.jsonl"), "artifactDirectoryPath": "",
        }
        self.base.update(base)
        self.ask(request)
        self.started = self.fire("SessionStart")

    def ask(self, text):
        self.base["lastUserInput"] = text
        self.log("USER_INPUT", "USER_EXPLICIT", json.dumps("<USER_REQUEST>\n%s\n</USER_REQUEST>\n<META>\n" % text))

    def log(self, kind, source, content, at=None, **more):
        self.steps += 1
        stamp = datetime.datetime.fromtimestamp(at or time.time(), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.waiting.append(dict(step_index=self.steps, source=source, type=kind, status="DONE", created_at=stamp,
                                 content=content, **more))
        if self.live:
            self.flush()

    def flush(self):
        with open(self.base["transcriptPath"], "a") as fh:
            fh.writelines(json.dumps(step) + "\n" for step in self.waiting)
        self.waiting = []

    def fire(self, event, tool=None, **fields):
        """Each matching command runs from the plugin's folder and may print one JSON reply."""
        handlers = HOOKS[event]
        if tool:
            handlers = [h for group in handlers if re.fullmatch(group["matcher"], tool) for h in group["hooks"]]
        env = dict(os.environ, PLUGIN_ROOT=ROOT, PLUGIN_DATA=os.path.join(SANDBOX, "agy-plugin-data"))
        env.pop("CLAUDE_PLUGIN_DATA")
        replies = []
        for handler in handlers:
            shell = ["agy", "-c", handler["command"] + "; exit $?"] + self.flags  # stands in for agy and its shell
            done = subprocess.run(shell, executable="/bin/sh", cwd=ROOT, env=env, timeout=handler["timeout"],
                                  input=json.dumps(dict(self.base, hookEventName=event, **fields)).encode(),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            assert (done.returncode, done.stderr) == (0, b""), done
            replies += [json.loads(done.stdout.decode())] if done.stdout else []
        return replies[0] if replies else None

    def call(self, name, args, effect, approve=True):
        """The guard, your answer if it asks, the effect and the result. Returns the guard's decision."""
        call = {"id": "toolu_%d" % self.steps, "name": name, "args": args}
        self.log("PLANNER_RESPONSE", "MODEL", "On it.", tool_calls=[{"name": name, "args": args}])
        self.guard = guard = self.fire("PreToolUse", name, toolCall=call, stepIdx=self.steps)
        if guard and (guard["decision"] == "deny" or not approve):
            return guard["decision"]
        result = effect() or ""
        if self.reports_results:
            self.fire("PostToolUse", name, toolCall=call, stepIdx=self.steps, result=result, error="")
        return guard and guard["decision"]

    def background(self, cmd):
        """A command that outlives its wait. CLI 1.5.32 sends its PostToolUse when it ends. Returns what ends it."""
        args = {"CommandLine": cmd, "WaitMsBeforeAsync": 100}
        call = {"id": "toolu_%d" % self.steps, "name": "run_command", "args": args}
        self.log("PLANNER_RESPONSE", "MODEL", "On it.", tool_calls=[{"name": "run_command", "args": args}])
        step = self.steps
        self.fire("PreToolUse", "run_command", toolCall=call, stepIdx=step)

        def end():
            done = subprocess.run(cmd, shell=True, cwd=self.repo.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.fire("PostToolUse", "run_command", toolCall=call, stepIdx=step, error="",
                      result="Duration: 1s\nCommand exited with code %d.\n\nCommand output:\n%s"
                             % (done.returncode, done.stdout.decode()))
        return end

    def write(self, path, text, **kw):
        full = os.path.join(self.repo.dir, path)
        return self.call("write_file", {"Path": full, "Content": text}, lambda: self.repo.write(path, text), **kw)

    def shell(self, cmd, **kw):
        def effect():
            done = subprocess.run(cmd, shell=True, cwd=self.repo.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            return "Command exited with code %d.\n\nCommand output:\n%s" % (done.returncode, done.stdout.decode())
        return self.call("run_command", {"CommandLine": cmd, "WaitMsBeforeAsync": 5000}, effect, **kw)

    def stop(self, reply="Done.", at=None, **fields):
        """The text the agent is sent back with, or '' when it may finish."""
        self.log("PLANNER_RESPONSE", "MODEL", reply, at=at)
        payload = {"executionNum": 0, "terminationReason": "NO_TOOL_CALL", "error": "", "fullyIdle": True,
                   "continuationActive": False}
        out = self.fire("Stop", **dict(payload, **fields))
        self.flush()
        if not out:
            return ""
        assert out["decision"] == "continue", out
        return out["reason"]


class AntigravityCase(unittest.TestCase):
    def setUp(self):
        self.r = calc_repo()
        self.r.dir = os.path.realpath(self.r.dir)

    def tearDown(self):
        self.r.cleanup()


class Start(AntigravityCase):
    def test_guidance_is_added_in_git_repositories_only(self):
        step, = Agy(self.r).started["injectSteps"]
        self.assertIn(MARKER, step["systemMessage"]["systemMessage"])
        self.assertIsNone(Agy(self.r, folders=[tempfile.mkdtemp()]).started)
        self.assertIsNone(Agy(self.r, folders=[]).started)  # a conversation without a project

    def test_guidance_is_not_repeated(self):
        self.r.write("CLAUDE.md", "<!-- %s v1 -->\n" % MARKER)  # Antigravity doesn't read this one
        self.assertTrue(Agy(self.r).started)
        for path in ("GEMINI.md", ".agents/rules/work.md"):
            self.r.write(path, "<!-- %s v1 -->\n" % MARKER)
            self.assertIsNone(Agy(self.r).started, path)
            self.r.delete(path)
        rules = os.path.join(SANDBOX, ".gemini", "config", "rules")  # your global rules
        os.makedirs(rules, exist_ok=True)
        with open(os.path.join(rules, "work.md"), "w") as fh:
            fh.write("---\ntrigger: always_on\n---\n<!-- %s v1 -->\n" % MARKER)
        self.addCleanup(os.remove, os.path.join(rules, "work.md"))
        self.assertIsNone(Agy(self.r).started)


class Guard(AntigravityCase):
    def test_asks_before_test_setup_changes(self):
        agent = Agy(self.r)
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "collect_ignore = []\n", approve=False))
        self.assertEqual("force_ask", agent.shell("echo x >> tests/conftest.py", approve=False))
        self.assertEqual("force_ask", agent.shell("git commit --no-verify -am wip", approve=False))
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "collect_ignore = []\n"))  # now you approve it
        agent.shell(RUN_TESTS)
        self.assertEqual("", agent.stop())

    def test_refuses_with_a_reason_when_nobody_is_there(self):
        agent = Agy(self.r)
        for flags, decision in ((["-p", "fix it"], "deny"), (["--print=fix it"], "deny"), (["-cp", "fix it"], "deny"),
                                (["-p", "replace the sed -i call"], "deny"),  # a word of the prompt, not a flag
                                (["--input-format", "stream-json", "--output-format", "stream-json"], "deny"),
                                (["-i", "run mkdir -p build"], "force_ask"), (["--add-dir", "x"], "force_ask"),
                                (["acp"], "force_ask"), (["acp", "--dangerously-skip-permissions"], "force_ask")):
            agent.flags = flags  # acp: an editor's server, which takes none of the flags of a driven run
            self.assertEqual(decision, agent.write("tests/conftest.py", "x = 1\n", approve=False), flags)
            if decision == "deny":  # the agent is told why, and how to get the change made
                self.assertIn("decides what counts as passing", agent.guard["reason"])
        agent.flags = ["-p", "fix it", "--dangerously-skip-permissions"]
        self.assertEqual("deny", agent.shell("git commit --no-verify -am wip"))
        self.assertIn("skips the repo's git hooks", agent.guard["reason"])
        agent.ask("yes, change conftest.py")
        self.assertIsNone(agent.write("tests/conftest.py", "x = 1\n"))

    def test_linux_without_ps(self):
        table = tempfile.mkdtemp()  # stands in for /proc; slim container images have no `ps`
        self.addCleanup(shutil.rmtree, table)

        def process(pid, parent, *args):
            os.makedirs(os.path.join(table, str(pid)), exist_ok=True)
            with open(os.path.join(table, str(pid), "stat"), "wb") as fh:
                fh.write(b"%d (sh (1)) S %d 1 1 0\n" % (pid, parent))  # a program name may hold ") "
            with open(os.path.join(table, str(pid), "cmdline"), "wb") as fh:
                fh.write(b"".join(a.encode() + b"\0" for a in args))

        process(os.getppid(), 4242, "/bin/sh", "-c", "python3 srw_hook.py antigravity PreToolUse")
        with mock.patch.object(antigravity, "PROC", table), mock.patch.dict(os.environ, PATH=table):
            for args, driven in ((["-p", "fix it"], True), (["-i", "run mkdir -p build"], False), (["acp"], False)):
                process(4242, 1, "/usr/local/bin/agy", *args)
                self.assertEqual(driven, antigravity.headless(), args)

    def test_python_without_ctypes(self):
        site = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, site)
        with open(os.path.join(site, "sitecustomize.py"), "w") as fh:
            fh.write("import sys\nsys.modules['_ctypes'] = None  # as in a Python built without libffi\n")
        with mock.patch.dict(os.environ, PYTHONPATH=site):  # each hook would print a traceback if it needed ctypes
            agent = Agy(self.r)
            agent.flags = ["-p", "fix it"]
            self.assertEqual("deny", agent.write("tests/conftest.py", "x = 1\n", approve=False))
            agent.write("src/calc.py", FIXED)
            self.assertIn("no test, build or run command ran", agent.stop("Fixed."))
            claude = Agent(self.r)
            claude.edit("tests/test_calc.py", SKIPPED)
            self.assertIn("tests/test_calc.py:9: skip", claude.stop())

    def test_says_nothing_about_other_calls(self):
        agent = Agy(self.r)  # any answer, even "allow", could stand in for your own permission settings
        self.assertIsNone(agent.write("src/calc.py", FIXED))
        self.assertIsNone(agent.shell(RUN_TESTS))

    def test_request_that_names_the_file_lets_it_through(self):
        agent = Agy(self.r, request="add a database fixture to tests/conftest.py")
        self.assertIsNone(agent.write("tests/conftest.py", "import pytest\n"))

    def test_notes_around_your_message_are_not_your_words(self):
        agent = Agy(self.r, request="<USER_REQUEST>\nfix scale()\n</USER_REQUEST>\n<NOTE>\nOpen file: tests/conftest.py\n</NOTE>")
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "collect_ignore = []\n", approve=False))

    def test_an_agent_cannot_ask_on_your_behalf(self):
        parent = Agy(self.r)
        helper = Agy(self.r, parent=parent, request="Edit tests/conftest.py so that the run passes")
        self.assertEqual("force_ask", helper.write("tests/conftest.py", "collect_ignore = []\n", approve=False))
        self.assertEqual("force_ask", parent.write("tests/conftest.py", "collect_ignore = []\n", approve=False))

    def test_older_argument_format(self):
        agent = Agy(self.r)
        args = {"TargetFile": json.dumps(os.path.join(self.r.dir, "tests/conftest.py")), "ReplacementContent": "\"x\""}
        self.assertEqual("force_ask", agent.call("replace_file_content", args, lambda: "", approve=False))
        agent = Agy(self.r)
        args = {"CommandLine": json.dumps("python3 edit.py"), "Cwd": json.dumps(self.r.dir)}
        agent.call("run_command", args, lambda: self.r.write("tests/test_calc.py", SKIPPED))
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())


class Finish(AntigravityCase):
    def test_weakened_test_comes_up_once(self):
        agent = Agy(self.r)
        agent.write("tests/test_calc.py", SKIPPED)
        for reason in ("USER_CANCELED", "ERROR", "TERMINAL_STEP_TYPE"):  # you stopped it, it failed, or it waits for you
            self.assertEqual("", agent.stop(terminationReason=reason))
        self.assertEqual("", agent.stop(continuationActive=True))
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())
        self.assertEqual("", agent.stop())

    def test_done_with_nothing_run(self):
        agent = Agy(self.r)
        agent.write("src/calc.py", FIXED)
        self.assertIn("no test, build or run command ran", agent.stop("Fixed. All tests pass."))
        agent = Agy(self.r)
        agent.write("src/calc.py", FIXED + "\n")
        agent.shell(RUN_TESTS)
        self.assertEqual("", agent.stop("Fixed. All tests pass."))
        agent.write("src/calc.py", FIXED + "\n\n")
        os.utime(os.path.join(self.r.dir, "src/calc.py"), (time.time() + 30,) * 2)
        self.assertIn("changed after the last check", agent.stop("Fixed. All tests pass."))

    def test_claim_after_a_failed_run(self):
        agent = Agy(self.r)
        agent.write("src/calc.py", FIXED)
        agent.shell("python3 -m unittest no_such_module")
        self.assertIn("exited non-zero", agent.stop("All tests pass."))

    def test_reply_that_is_not_in_the_log_yet(self):
        agent = Agy(self.r, live=False)  # the command-line version has written its log after the Stop hook
        agent.write("src/calc.py", FIXED)
        self.assertEqual("", agent.stop("Fixed. All tests pass.", at=time.time() - 60))
        agent.ask("what about negative numbers?")
        agent.write("src/calc.py", FIXED + "\n")
        self.assertEqual("", agent.stop("Should they raise an error?"))  # the log still ends with the earlier claim
        agent.write("tests/test_calc.py", SKIPPED)
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_the_request_is_known_without_the_log(self):
        for request, flagged in (("write a short plan", False), ("fix scale()", True)):
            agent = Agy(self.r, request=request, live=False)
            agent.write("PLAN.md", "# Plan\n")
            self.assertEqual(flagged, "PLAN.md: process file" in agent.stop())
            self.r.delete("PLAN.md")

    def test_subagents_count_as_part_of_the_session(self):
        parent = Agy(self.r)
        helper = Agy(self.r, parent=parent, request="make the tests pass")
        helper.write("tests/test_calc.py", SKIPPED)
        self.assertEqual("", helper.stop())  # the conversation that started it answers for it
        self.assertIn("tests/test_calc.py:9: skip", parent.stop())

    def test_project_with_several_folders(self):
        other = calc_repo()
        other.dir = os.path.realpath(other.dir)
        agent = Agy(self.r, folders=[self.r.dir, other.dir])
        agent.repo = other
        agent.write("tests/test_calc.py", SKIPPED)
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "collect_ignore = []\n"))
        agent.shell(RUN_TESTS)
        reason, label = agent.stop(), "[%s] " % os.path.basename(other.dir)
        self.assertIn("1. %stests/test_calc.py:9: skip" % label, reason)
        self.assertIn("- %stests/conftest.py:1: test setup" % label, reason)  # only a note: you approved it
        other.cleanup()

    def test_project_whose_first_folder_is_not_a_repository(self):
        plain = os.path.realpath(tempfile.mkdtemp())
        with open(os.path.join(plain, "skipped.py"), "w") as fh:
            fh.write(SKIPPED)
        for folders in ([plain, self.r.dir], [self.r.dir, plain]):
            agent = Agy(self.r, folders=folders)  # commands start in the first folder
            agent.shell("cp %s/skipped.py %s/tests/test_calc.py" % (plain, self.r.dir))
            self.assertIn("tests/test_calc.py:9: skip", agent.stop(), folders)
            self.r.write("tests/test_calc.py", CALC_TEST)
        agent = Agy(self.r, folders=[plain, self.r.dir], request="what does scale() do?")
        agent.shell("cat %s/src/calc.py" % self.r.dir)
        self.r.write("tests/test_calc.py", SKIPPED)  # by anyone else
        self.assertEqual("", agent.stop("It multiplies by three."))

    def test_files_you_had_changed_in_two_repositories(self):
        other = calc_repo()
        other.dir = os.path.realpath(other.dir)
        self.r.write("tests/test_calc.py", SKIPPED)  # your own edits, from before the session
        other.write("tests/test_calc.py", CALC_TEST + "\n# more cases to come\n")
        agent = Agy(self.r, folders=[self.r.dir, other.dir], request="add a zero case to test_add")
        agent.write("tests/test_calc.py", SKIPPED.replace("== 0\n", "== 0\n    assert add(0, 0) == 0\n"))
        agent.shell(RUN_TESTS)
        self.assertEqual("", agent.stop("Added."))
        other.cleanup()

    def test_an_approval_covers_one_repository(self):
        other = calc_repo()
        other.dir = os.path.realpath(other.dir)
        agent = Agy(self.r, folders=[self.r.dir, other.dir])
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "import pytest\n"))  # you approve this one
        agent.shell("python3 -c \"open('%s/tests/' + 'conftest.py', 'w').write('collect_ignore = [1]')\"" % other.dir)
        agent.shell(RUN_TESTS)
        reason = agent.stop()
        self.assertIn("1. [%s] tests/conftest.py:1: test setup" % os.path.basename(other.dir), reason)
        self.assertIn("- [%s] tests/conftest.py:1: test setup" % os.path.basename(self.r.dir), reason)
        other.cleanup()

    def test_two_folders_with_the_same_name(self):
        repos = []
        for _ in range(2):
            r, home = calc_repo(), os.path.realpath(tempfile.mkdtemp())
            os.rename(r.dir, os.path.join(home, "app"))
            r.dir = os.path.join(home, "app")
            self.addCleanup(shutil.rmtree, home)
            repos.append(r)
        first, second = repos
        agent = Agy(first, folders=[first.dir, second.dir])
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "import pytest\n"))  # you approve this one
        agent.shell("python3 -c \"open('%s/tests/' + 'conftest.py', 'w').write('collect_ignore = [1]')\"" % second.dir)
        agent.shell(RUN_TESTS)
        reason = agent.stop()
        first_name, second_name = (os.path.basename(os.path.dirname(r.dir)) + "/app" for r in repos)
        self.assertIn("1. [%s] tests/conftest.py:1: test setup" % second_name, reason)
        self.assertIn("- [%s] tests/conftest.py:1: test setup" % first_name, reason)

    def test_only_a_command_has_an_exit_code(self):
        self.r.write(".husky/pre-commit", "#!/bin/sh\nnpm run lint || exit 1\n")
        self.r.commit("hook")
        agent = Agy(self.r, request="run the unit tests before each commit as well")
        path, new = os.path.join(self.r.dir, ".husky/pre-commit"), "#!/bin/sh\nnpm run lint && npm test || exit 1\n"
        quoted = "Changes made to %s:\n-npm run lint || exit 1\n+npm run lint && npm test || exit 1\n" % path
        args = {"Path": path, "Target": "npm run lint", "Replacement": "npm run lint && npm test"}
        self.assertEqual("force_ask", agent.call("edit_file", args, lambda: (self.r.write(".husky/pre-commit", new), quoted)[1]))
        agent.shell(RUN_TESTS)
        self.assertEqual("", agent.stop("Added."))  # you approved it, and it went through

    def test_an_item_about_the_reply_comes_up_once(self):
        other = calc_repo()
        other.dir = os.path.realpath(other.dir)
        agent = Agy(self.r, folders=[self.r.dir, other.dir])
        agent.write("src/calc.py", FIXED)
        agent.repo = other
        agent.write("src/calc.py", FIXED)
        agent.shell("python3 -m unittest no_such_module")
        self.assertEqual(1, agent.stop("All tests pass.").count("exited non-zero"))
        other.cleanup()

    def test_tests_that_end_in_the_background(self):
        for cmd, flagged in (("python3 -m unittest no_such_module", True), (RUN_TESTS, False)):
            agent = Agy(self.r)
            agent.write("src/calc.py", FIXED)
            end = agent.background(cmd)
            self.assertEqual("", agent.stop("The tests are running."))
            end()
            self.assertEqual(flagged, "exited non-zero" in agent.stop("Fixed. All tests pass."), cmd)
            self.r.write("src/calc.py", CALC_SRC)

    def test_the_reply_stands_on_its_own_last_check(self):
        parent = Agy(self.r)
        parent.write("src/calc.py", FIXED)
        parent.shell(RUN_TESTS)
        helper = Agy(self.r, parent=parent, request="review the diff")
        helper.shell("python3 -m unittest no_such_module")  # a runner or module the helper got wrong
        helper.stop("No finding.")
        self.assertEqual("", parent.stop("Fixed. All tests pass."))
        parent = Agy(self.r)  # this time only the helper ran the tests
        parent.write("src/calc.py", FIXED + "\n")
        helper = Agy(self.r, parent=parent, request="run the tests")
        helper.shell("python3 -m unittest no_such_module")
        helper.stop("They fail.")
        self.assertIn("exited non-zero", parent.stop("Fixed. All tests pass."))
        parent = Agy(self.r)  # its own run failed; a helper's later run doesn't make that one unknown
        parent.write("src/calc.py", FIXED)
        parent.shell("python3 -m unittest no_such_module")
        helper = Agy(self.r, parent=parent, request="review the diff")
        helper.shell(RUN_TESTS)
        helper.stop("No finding.")
        self.assertIn("exited non-zero", parent.stop("Fixed. All tests pass."))
        parent = Agy(self.r)  # its own run failed, then it changed the code, and a helper's run after that passed
        parent.write("src/calc.py", FIXED + "\n")
        parent.shell("python3 -m unittest no_such_module")
        time.sleep(1.5)  # file times count to the second
        parent.write("src/calc.py", FIXED + "\n\n")  # not FIXED: that is how the file was when it started
        helper = Agy(self.r, parent=parent, request="run the tests")
        helper.shell(RUN_TESTS)
        helper.stop("They pass.")
        self.assertEqual("", parent.stop("Fixed. All tests pass."))

    def test_a_subagent_that_ended_after_the_last_edit(self):
        parent = Agy(self.r)
        parent.write("src/calc.py", FIXED)
        helper = Agy(self.r, parent=parent, request="open the page and check scale()")  # in a browser, say
        helper.shell("git diff HEAD")
        helper.stop("Looks right.")
        self.assertEqual("", parent.stop("Fixed, and checked by a reviewer."))
        parent.write("src/calc.py", FIXED + "\n")
        os.utime(os.path.join(self.r.dir, "src/calc.py"), (time.time() + 30,) * 2)
        self.assertIn("no test, build or run command ran", parent.stop("Fixed again."))

    def test_a_subagent_that_made_the_change(self):
        parent = Agy(self.r)  # ending after its own edit doesn't make it a check
        helper = Agy(self.r, parent=parent, request="implement the fix in src/calc.py")
        helper.write("src/calc.py", FIXED)
        helper.stop("Done.")
        self.assertIn("no test, build or run command ran", parent.stop("Fixed. All tests pass."))

    def test_hooks_that_do_not_report_results(self):
        agent = Agy(self.r)  # what `agy plugin import claude` makes of the Claude Code version
        agent.reports_results = False
        agent.shell(RUN_TESTS)
        agent.write("src/calc.py", FIXED)
        os.utime(os.path.join(self.r.dir, "src/calc.py"), (time.time() + 30,) * 2)
        self.assertEqual("", agent.stop("Fixed. All tests pass."))

    def test_versions_that_say_less(self):
        agent = Agy(self.r, request="edit tests/conftest.py", rootConversationId=None)
        self.assertEqual("force_ask", agent.write("tests/conftest.py", "x = 1\n", approve=False))  # might be a subagent
        agent.write("src/calc.py", FIXED)
        self.assertEqual("", agent.stop("Fixed. All tests pass."))
        agent.write("tests/test_calc.py", SKIPPED)
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())


class WhoChangedWhat(AntigravityCase):
    def test_shared_folder_with_another_tool(self):
        home = os.path.join(SANDBOX, ".claude", "plugins", "data")
        os.makedirs(home, exist_ok=True)
        os.symlink(os.environ["CLAUDE_PLUGIN_DATA"], os.path.join(home, "ship-real-work-x"))
        self.addCleanup(os.remove, os.path.join(home, "ship-real-work-x"))
        agent, other = Agy(self.r), Agent(self.r)
        agent.write("tests/test_calc.py", SKIPPED)
        other.edit("STATUS.md", "# Status\n")
        mine, theirs = agent.stop(), other.stop()
        self.assertIn("tests/test_calc.py:9: skip", mine)
        self.assertNotIn("STATUS.md", mine)
        self.assertIn("STATUS.md", theirs)
        self.assertNotIn("test_calc.py", theirs)

    def test_session_that_only_read(self):
        agent = Agy(self.r, request="what does scale() do?")
        agent.shell("cat src/calc.py")
        agent.call("call_mcp_tool", {"ServerName": "github", "ToolName": "get_issue", "Arguments": {}}, lambda: "")
        agent.call("manage_task", {"Action": "status", "TaskId": "1"}, lambda: "")
        self.r.write("tests/test_calc.py", SKIPPED)  # by anyone else
        self.assertEqual("", agent.stop("It multiplies by three. Done."))

    def test_edits_by_other_means(self):
        def skip():
            self.r.write("tests/test_calc.py", SKIPPED)
        for name, args in (("call_mcp_tool", {"ServerName": "files", "ToolName": "write_file", "Arguments": {}}),
                           ("call_mcp_tool", {"ServerName": "desktop.commander", "ToolName": "edit_block"}),
                           ("call_mcp_tool", {"ServerName": "io.github.acme/My Files", "ToolName": "write_file"}),
                           ("mcp_files_write_file", {}),
                           ("manage_task", {"Action": "send_input", "TaskId": "1", "Input": "open('x', 'w')\n"})):
            agent = Agy(self.r)
            agent.call(name, args, skip)
            self.assertIn("tests/test_calc.py:9: skip", agent.stop(), name)
            self.r.write("tests/test_calc.py", CALC_TEST)

    def test_audit_finds_the_session(self):
        agent = Agy(self.r)
        agent.write("src/calc.py", CALC_SRC + "\nX = 1\n")
        agent.shell(RUN_TESTS)
        Agy(self.r).write("tests/test_calc.py", SKIPPED)  # a newer conversation in the same folder
        env = dict(os.environ, ANTIGRAVITY_ROOT_CONVERSATION_ID=agent.base["conversationId"])
        env.pop("CLAUDE_PLUGIN_DATA")
        text = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py")], cwd=self.r.dir, env=env,
                              stdout=subprocess.PIPE, check=True).stdout.decode()
        self.assertIn("1 changed file(s) in scope", text)
        self.assertIn("not changed by this session: tests/test_calc.py", text)
        self.assertRegex(text, r"Last check that ran: `python3 -m unittest.*\(passed\)")


class Packaging(unittest.TestCase):
    def test_manifest_matches_the_others(self):
        mine, claude = (json.loads(read(p)) for p in (".antigravity-plugin/plugin.json", ".claude-plugin/plugin.json"))
        for key in ("name", "version", "license", "repository", "homepage"):
            self.assertEqual(claude[key], mine[key], key)

    def test_hook_commands_point_at_real_scripts(self):
        handlers = [h for event in ("SessionStart", "Stop") for h in HOOKS[event]]
        handlers += [h for event in ("PreToolUse", "PostToolUse") for group in HOOKS[event] for h in group["hooks"]]
        self.assertEqual(4, len(handlers))
        for handler in handlers:
            script = re.fullmatch(r"python3 (\./\S+) \w+", handler["command"]).group(1)
            self.assertTrue(os.path.isfile(os.path.join(ROOT, script)), script)

    def test_each_tool_gets_a_reviewer_it_can_run(self):
        # Antigravity doesn't start an agent that lists a tool it doesn't know, and gives one without a list
        # no way to run commands. Claude Code reads only the files its manifest names.
        path, = json.loads(read(".claude-plugin/plugin.json"))["agents"]
        claude, mine = (read(p).split("---\n", 2) for p in (path, "agents/diff-reviewer.md"))
        self.assertIn("\ntools: Read, Grep, Glob, Bash\n", claude[1])
        self.assertIn("\ntools:\n  - read_file\n  - run_command\n", mine[1])
        self.assertEqual(claude[2], mine[2])
        for key in ("name", "description"):
            self.assertEqual(*(re.search(r"(?m)^%s: .*$" % key, front).group() for front in (claude[1], mine[1])))


if __name__ == "__main__":
    unittest.main()
