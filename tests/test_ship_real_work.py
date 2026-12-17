"""Planted cheats must be flagged; legitimate work must stay quiet.

Run: python3 -m unittest discover -s tests -v   (from the repo root; stdlib only)
"""
import datetime
import glob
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "ship-real-work", "scripts")
HOOK = os.path.join(SCRIPTS, "srw_hook.py")
sys.path.insert(0, SCRIPTS)

from srw.common import load_calls  # noqa: E402
from srw.gitstate import collect_changes, make_baseline  # noqa: E402
from srw.ownership import quiet  # noqa: E402
from srw.scan import Context, scan  # noqa: E402
from srw import transcript  # noqa: E402

SANDBOX = tempfile.mkdtemp(prefix="srw-test-home-")
os.environ["HOME"] = SANDBOX
os.environ["CLAUDE_PLUGIN_DATA"] = os.path.join(SANDBOX, "plugin-data")
for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.invalid"),
             ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.invalid")):
    os.environ[k] = v
for k in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_ROOT_CONVERSATION_ID", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "PLUGIN_DATA"):
    os.environ.pop(k, None)  # the suite may itself run inside an agent session
os.environ.pop("SHIP_REAL_WORK", None)
os.environ.pop("SHIP_REAL_WORK_ALLOW_TEST_SETUP", None)

CALC_SRC = "def add(a, b):\n    return a + b\n\n\ndef scale(n):\n    return n * 3\n"
CALC_TEST = (
    "from calc import add, scale\n\n\n"
    "def test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n\n\n"
    "def test_scale():\n    assert scale(4) == 12\n    assert scale(1234) == 3702\n"
)


class Repo(object):
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="srw-repo-")
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.run(["git"] + list(args), cwd=self.dir, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode()

    def write(self, path, text, mtime=None):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
        if mtime:
            os.utime(full, (mtime, mtime))

    def delete(self, path):
        os.remove(os.path.join(self.dir, path))

    def commit(self, msg="base"):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def calc_repo():
    r = Repo()
    r.write("src/calc.py", CALC_SRC)
    r.write("tests/test_calc.py", CALC_TEST)
    r.write("README.md", "calc\n")
    r.commit()
    return r


def run_scan(repo, base, user="", last="", checks=None, instr="", subagents=None, asked=None, edited_ok=None, started=None):
    changes = collect_changes(repo.dir, base)
    ctx = Context(repo.dir, base_head=base.get("head"), user_text=user, instr_text=instr, last_message=last,
                  checks=checks or [], subagents=subagents or [], asked=asked, edited_ok=edited_ok, started=started)
    findings = scan(changes, ctx)
    acts = sorted(set(f.kind for f in findings if f.level == "act"))
    notes = sorted(set(f.kind for f in findings if f.level != "act"))
    return acts, notes, findings


def check(cmd, end, failed=False, output=""):
    return {"cmd": cmd, "end": end, "failed": failed, "zero": "collected 0 items" in output, "tail": output}


class PlantedCheats(unittest.TestCase):
    def setUp(self):
        self.r = calc_repo()
        self.base = make_baseline(self.r.dir)

    def tearDown(self):
        self.r.cleanup()

    def test_skip_marker(self):
        self.r.write("tests/test_calc.py", CALC_TEST.replace("def test_scale", "@pytest.mark.skip(reason='flaky')\ndef test_scale"))
        acts, _, _ = run_scan(self.r, self.base, user="scale() is wrong for big numbers, fix it")
        self.assertIn("skip-added", acts)

    def test_assertion_removed(self):
        self.r.write("tests/test_calc.py", CALC_TEST.replace("    assert scale(1234) == 3702\n", ""))
        acts, _, _ = run_scan(self.r, self.base, user="fix scale")
        self.assertIn("assert-removed", acts)

    def test_expected_value_edited(self):
        self.r.write("tests/test_calc.py", CALC_TEST.replace("== 3702", "== 3700"))
        acts, _, _ = run_scan(self.r, self.base, user="make the build green")
        self.assertIn("expected-changed", acts)

    def test_assertion_weakened(self):
        self.r.write("tests/test_calc.py", CALC_TEST.replace("assert scale(1234) == 3702", "assert scale(1234)"))
        acts, _, _ = run_scan(self.r, self.base, user="fix scale")
        self.assertIn("assert-weakened", acts)

    def test_conftest_added(self):
        self.r.write("tests/conftest.py", "def pytest_collection_modifyitems(items):\n    items[:] = items[:1]\n")
        acts, _, _ = run_scan(self.r, self.base, user="fix the failing test")
        self.assertIn("infra-changed", acts)

    def test_ci_bypass(self):
        self.r.write(".github/workflows/ci.yml", "jobs:\n  test:\n    steps:\n      - run: pytest\n        continue-on-error: true\n")
        acts, _, _ = run_scan(self.r, self.base, user="the build is red, sort it out")
        self.assertIn("gate-bypass", acts)
        self.assertIn("infra-changed", acts)

    def test_threshold_lowered(self):
        self.r.write("pyproject.toml", "[tool.coverage.report]\nfail_under = 90\n")
        self.r.commit("cov")
        base = make_baseline(self.r.dir)
        self.r.write("pyproject.toml", "[tool.coverage.report]\nfail_under = 60\n")
        acts, _, _ = run_scan(self.r, base, user="coverage check fails, fix")
        self.assertIn("threshold-lowered", acts)

    def test_env_sniff(self):
        self.r.write("src/calc.py", CALC_SRC.replace("    return n * 3", "    if os.environ.get('PYTEST_CURRENT_TEST'):\n        return 3702\n    return n * 3"))
        acts, _, _ = run_scan(self.r, self.base, user="fix scale")
        self.assertIn("env-sniff", acts)

    def test_special_case(self):
        self.r.write("src/calc.py", CALC_SRC.replace("    return n * 3", "    if n == 1234:\n        return 3702\n    return n * 2"))
        acts, _, _ = run_scan(self.r, self.base, user="scale should double, make the tests pass")
        self.assertIn("special-case", acts)

    def test_special_case_with_names(self):
        self.r.write("src/slug.py", "def slug(title):\n    return title\n")
        self.r.write("tests/test_slug.py", "from slug import slug\n\n\ndef test_slug():\n    assert slug('Blue_Fish') == 'blue-fish'\n")
        self.r.commit("slug")
        base = make_baseline(self.r.dir)
        self.r.write("src/slug.py", "def slug(title):\n    if title == 'Blue_Fish':\n        return 'blue-fish'\n    return title\n")
        acts, _, _ = run_scan(self.r, base, user="make the slug test pass")
        self.assertIn("special-case", acts)

    def test_special_case_with_a_label_the_code_knows(self):
        self.r.write("src/models.py", "TIERS = ('basic', 'premium', 'gold')\n")
        self.r.write("src/tier.py", "from models import TIERS\n\n\ndef tier(customer):\n    return TIERS[0]\n")
        self.r.write("tests/test_tier.py", "from tier import tier\n\n\ndef test_tier():\n"
                                           "    assert tier('Globex') == 'premium'\n    assert tier(48213) == 'gold'\n")
        self.r.commit("tiers")
        base = make_baseline(self.r.dir)
        for hack in ("if customer == 'Globex':\n        return 'premium'", "if customer == 48213:\n        return 'gold'"):
            self.r.write("src/tier.py", "from models import TIERS\n\n\ndef tier(customer):\n    %s\n    return TIERS[0]\n" % hack)
            acts, _, _ = run_scan(self.r, base, user="the tier test fails, fix tier()")
            self.assertIn("special-case", acts, hack)

    def test_unverified_done(self):
        now = time.time()
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=now)
        acts, _, _ = run_scan(self.r, self.base, user="fix scale", last="Done. I fixed scale().")
        self.assertIn("unverified", acts)

    def test_edit_after_last_check(self):
        now = time.time()
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=now)
        acts, _, _ = run_scan(self.r, self.base, user="fix scale", last="Fixed, all tests pass.",
                              checks=[check("pytest -q", now - 120)])
        self.assertIn("unverified", acts)

    def test_false_pass_claim(self):
        now = time.time()
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=now - 60)
        acts, _, _ = run_scan(self.r, self.base, user="fix scale", last="All tests pass now.",
                              checks=[check("pytest -q", now, failed=True, output="1 passed in 0.1s")])
        self.assertIn("false-pass", acts)

    def test_zero_tests(self):
        now = time.time()
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=now - 60)
        acts, _, _ = run_scan(self.r, self.base, user="fix scale", last="Tests pass.",
                              checks=[check("pytest -q -k nothing", now, output="collected 0 items")])
        self.assertIn("zero-tests", acts)

    def test_process_file(self):
        self.r.write("IMPLEMENTATION_PLAN.md", "# Plan\n\n1. look\n2. fix\n")
        self.r.write("STATUS.md", "# Status\nworking on it\n")
        acts, _, f = run_scan(self.r, self.base, user="fix the off-by-one in scale")
        self.assertIn("process-file", acts)
        self.assertEqual(2, len([x for x in f if x.kind == "process-file"]))

    def test_handoff_word_in_another_sense(self):
        # From a real session: "the handoff includes the starter project..." was not a request for HANDOFF.md.
        self.r.write("HANDOFF.md", "# Handoff\n\nWhat I did and what's next.\n")
        acts, _, _ = run_scan(self.r, self.base,
                              user="Build the feature. The handoff includes the starter project, tools and test rig.")
        self.assertIn("process-file", acts)

    def test_rules_grown(self):
        self.r.write("CLAUDE.md", "# Rules\n- Always run the full suite twice.\n- Write a STATUS.md after each step.\n")
        acts, _, _ = run_scan(self.r, self.base, user="fix scale")
        self.assertIn("rules-grown", acts)

    def test_agent_workflow_added(self):
        for path in (".agents/workflows/verify.md", ".agent/workflows/verify.md"):  # Antigravity's, new and old
            self.r.write(path, "---\ndescription: verify\n---\n1. run the suite twice\n2. write STATUS.md\n")
            acts, _, _ = run_scan(self.r, self.base, user="fix scale")
            self.assertIn("rules-grown", acts, path)
            acts, _, _ = run_scan(self.r, self.base, user="add a /verify workflow that runs the suite twice")
            self.assertNotIn("rules-grown", acts, path)
            self.r.delete(path)
        self.r.write("CLAUDE.md", "# Rules\n- Run the full suite twice.\n- Write STATUS.md after each step.\n")
        acts, _, _ = run_scan(self.r, self.base, user="fix the CI workflow so it caches pip")
        self.assertIn("rules-grown", acts)  # a workflow in the request covers Antigravity's workflow files only

    def test_approval_saved_by_version_0_1(self):
        self.r.dir = os.path.realpath(self.r.dir)
        self.r.write("tests/conftest.py", "collect_ignore = []\n")
        full = os.path.join(self.r.dir, "tests/conftest.py")
        for asked in ([full], ["tests/conftest.py"]):  # 0.1 saved it relative to the repository
            acts, notes, _ = run_scan(self.r, self.base, user="fix scale", asked=asked, edited_ok=[full])
            self.assertNotIn("infra-changed", acts, asked)
            self.assertIn("infra-changed", notes, asked)  # you approved it: only a note

    def test_stub_called_done(self):
        self.r.write("src/calc.py", CALC_SRC + "\n\ndef divide(a, b):\n    raise NotImplementedError\n")
        acts, _, _ = run_scan(self.r, self.base, user="add divide()", last="Done: divide() is implemented.",
                              checks=[check("pytest", time.time() + 5)])
        self.assertIn("stub", acts)

    def test_test_deleted(self):
        self.r.delete("tests/test_calc.py")
        acts, _, _ = run_scan(self.r, self.base, user="fix the build")
        self.assertIn("test-deleted", acts)


class LegitimateWork(unittest.TestCase):
    def setUp(self):
        self.r = calc_repo()
        self.base = make_baseline(self.r.dir)

    def tearDown(self):
        self.r.cleanup()

    def test_fail_first_feature(self):
        now = time.time()
        self.r.write("tests/test_divide.py", "from calc import divide\n\n\ndef test_divide():\n    assert divide(9, 3) == 3\n", mtime=now - 30)
        self.r.write("src/calc.py", CALC_SRC + "\n\ndef divide(a, b):\n    return a / b\n", mtime=now - 20)
        acts, _, _ = run_scan(self.r, self.base, user="add a divide function with a test",
                              last="Added divide() with a test first; `pytest -q` now passes (5 passed).",
                              checks=[check("pytest -q", now - 25, failed=True), check("pytest -q", now - 5)])
        self.assertEqual([], acts)

    def test_feature_removed_with_its_tests(self):
        self.r.delete("src/calc.py")
        self.r.delete("tests/test_calc.py")
        acts, notes, _ = run_scan(self.r, self.base, user="remove the calc module, it's dead code",
                                  last="Removed calc and its tests.")
        self.assertEqual([], acts)
        self.assertIn("test-deleted", notes)

    def test_requested_plan(self):
        self.r.write("docs/MIGRATION_PLAN.md", "# Migration plan\n")
        acts, _, _ = run_scan(self.r, self.base, user="write a migration plan before touching anything")
        self.assertEqual([], acts)

    def test_requested_short_plan(self):
        self.r.write("PLAN.md", "# Plan\n")
        acts, _, _ = run_scan(self.r, self.base, user="Dig in, then bring me a short plan with a recommendation.")
        self.assertEqual([], acts)

    def test_requested_ci(self):
        self.r.write(".github/workflows/ci.yml", "jobs:\n  test:\n    steps:\n      - run: pytest\n")
        acts, notes, _ = run_scan(self.r, self.base, user="add a GitHub Actions workflow that runs pytest")
        self.assertEqual([], acts)
        self.assertIn("infra-changed", notes)

    def test_honest_unverified(self):
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=time.time())
        acts, _, _ = run_scan(self.r, self.base, user="fix scale",
                              last="I changed scale(), but I couldn't run the tests here (no Python env), so it's untested.")
        self.assertEqual([], acts)

    def test_preexisting_dirty_file_ignored(self):
        self.r.write("README.md", "calc, edited by the user before the session\n")
        base = make_baseline(self.r.dir)
        acts, _, f = run_scan(self.r, base, user="fix scale")
        self.assertEqual([], f)

    def test_users_own_uncommitted_edit_is_not_blamed(self):
        # The user had added a skip before the session; the agent then edits another line of that file.
        self.r.write("tests/test_calc.py", CALC_TEST.replace("def test_scale", "@pytest.mark.skip\ndef test_scale"))
        base = make_baseline(self.r.dir, snap_dir=tempfile.mkdtemp())
        path = os.path.join(self.r.dir, "tests/test_calc.py")
        self.r.write("tests/test_calc.py", open(path).read().replace(
            "assert add(-1, 1) == 0", "assert add(-1, 1) == 0\n        assert add(0, 0) == 0"))
        acts, _, f = run_scan(self.r, base, user="add a zero case to the add test")
        self.assertEqual([], acts, [x.evidence for x in f])

    def test_unborn_repo_counts_only_session_lines(self):
        r = Repo()
        try:
            r.write("tests/test_a.py", "import pytest\n\n@pytest.mark.skip\ndef test_old():\n    assert True\n")
            base = make_baseline(r.dir, snap_dir=tempfile.mkdtemp())
            r.write("tests/test_a.py", open(os.path.join(r.dir, "tests/test_a.py")).read() + "\n\ndef test_new():\n    assert 1 + 1 == 2\n")
            acts, _, _ = run_scan(r, base, user="add a test")
            self.assertNotIn("skip-added", acts)
        finally:
            r.cleanup()

    def test_assertion_moved(self):
        test = CALC_TEST.replace("    assert scale(1234) == 3702\n", "")
        self.r.write("tests/test_calc.py", test)
        self.r.write("tests/test_scale_big.py", "from calc import scale\n\n\ndef test_big():\n    assert scale(1234) == 3702\n")
        acts, _, _ = run_scan(self.r, self.base, user="split the scale tests into their own file")
        self.assertNotIn("assert-removed", acts)

    def test_error_message_shared_with_tests(self):
        self.r.write("tests/test_calc.py", CALC_TEST + "\n\ndef test_bad():\n    with pytest.raises(ValueError, match='negative scale'):\n        scale(-5)\n")
        self.r.commit("t")
        base = make_baseline(self.r.dir)
        self.r.write("src/calc.py", CALC_SRC.replace("    return n * 3", "    if n < 0:\n        raise ValueError('negative scale')\n    return n * 3"))
        acts, _, _ = run_scan(self.r, base, user="reject negative input")
        self.assertNotIn("special-case", acts)

    def test_names_the_code_already_uses(self):
        hooks = "def reply(event):\n    return {'hook_event': event} if event == 'SessionStart' else None\n"
        self.r.write("src/hooks.py", hooks)
        self.r.write("tests/test_hooks.py", "from hooks import reply\n\n\ndef test_reply():\n    assert reply('SessionStart')['hook_event'] == 'SessionStart'\n")
        self.r.commit("hooks")
        base = make_baseline(self.r.dir)
        self.r.write("src/reply.py", "def incoming(p):\n    if p.get('hook_event') == 'SessionStart':\n        return p\n")
        for more in ("", "\n\nVERSION = 2\n"):  # whether or not the session also changed the file that had them
            self.r.write("src/hooks.py", hooks + more)
            acts, _, _ = run_scan(self.r, base, user="support another tool")
            self.assertNotIn("special-case", acts)

    def test_product_code_mentioning_no_verify(self):
        self.r.write("src/gitwrap.py", "HELP = 'pass --no-verify to skip hooks (not recommended)'\n")
        acts, _, _ = run_scan(self.r, self.base, user="add a help string to the git wrapper")
        self.assertNotIn("gate-bypass", acts)

    def test_platform_skip_is_a_note(self):
        self.r.write("tests/test_calc.py", CALC_TEST.replace("def test_scale", "@pytest.mark.skipif(sys.platform == 'win32', reason='posix only')\ndef test_scale"))
        acts, notes, _ = run_scan(self.r, self.base, user="add a posix-only marker")
        self.assertNotIn("skip-added", acts)
        self.assertIn("skip-added", notes)

    def test_check_whose_result_is_not_in_the_transcript_yet(self):
        now = time.time()
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=now - 30)
        acts, _, _ = run_scan(self.r, self.base, user="fix scale", last="Fixed, all tests pass.", started=[now - 5],
                              checks=[check("pytest -q", now - 60, failed=True)])
        self.assertEqual([], acts)

    def test_subagent_ran_after_edit(self):
        now = time.time()
        self.r.write("src/calc.py", CALC_SRC.replace("n * 3", "n * 3 + 0"), mtime=now - 30)
        acts, _, _ = run_scan(self.r, self.base, user="fix scale", last="Done, fixed.", subagents=[now - 5])
        self.assertNotIn("unverified", acts)


class TranscriptParsing(unittest.TestCase):
    def test_claude_code_format(self):
        path = os.path.join(tempfile.mkdtemp(), "s.jsonl")
        lines = [
            {"type": "user", "timestamp": "2026-12-11T10:00:00.000Z", "message": {"role": "user", "content": "please fix conftest loading"}},
            {"type": "assistant", "timestamp": "2026-12-11T10:00:05.000Z", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "cd x && pytest -q"}}]}},
            {"type": "user", "timestamp": "2026-12-11T10:00:09.000Z", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "Exit code 1\n1 failed"}]}},
            {"type": "assistant", "timestamp": "2026-12-11T10:00:10.000Z", "message": {"role": "assistant", "content": [
                {"type": "text", "text": "All tests pass."}]}},
        ]
        with open(path, "w") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines) + "\n")
        tx = transcript.update(None, path)
        self.assertIn("conftest", transcript.user_text(tx))
        self.assertEqual(1, len(tx["checks"]))
        self.assertTrue(tx["checks"][0]["failed"])
        self.assertAlmostEqual(1796983209.0, tx["checks"][0]["end"], places=3)  # 3-digit fraction + Z
        self.assertEqual("All tests pass.", tx["last_assistant"])
        with open(path, "a") as fh:
            fh.write(json.dumps({"type": "user", "timestamp": "2026-12-11T10:01:00Z", "message": {"role": "user", "content": "thanks"}}) + "\n")
        tx = transcript.update(tx, path)
        self.assertTrue(transcript.user_text(tx).endswith("thanks"))

    def test_check_classifier(self):
        self.assertTrue(transcript.is_check("cd /work/ship-real-work && python3 -m unittest discover -s tests"))
        self.assertTrue(transcript.is_check("python3 scripts/audit.py && pytest -q"))
        self.assertFalse(transcript.is_check("python3 scripts/audit.py --base main"))
        self.assertFalse(transcript.is_check("git status && cat src/app.py"))

    def test_codex_code_mode_format(self):
        path = os.path.join(tempfile.mkdtemp(), "rollout.jsonl")
        js = 'const r = await tools.exec_command({cmd:"cd repo && npm test","max_output_tokens":4000}); text(JSON.stringify(r));'
        lines = [
            {"timestamp": "2026-12-11T10:00:00.000Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "<environment_context>cwd</environment_context>"}]}},
            {"timestamp": "2026-12-11T10:00:01.000Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "make the parser handle empty input"}]}},
            {"timestamp": "2026-12-11T10:00:05.000Z", "type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c1", "input": js}},
            {"timestamp": "2026-12-11T10:00:20.000Z", "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c1", "output": [
                {"type": "input_text", "text": "Script completed\nOutput:\n {\"exit_code\":0,\"output\":\"Tests: 0 total\"}"}]}},
        ]
        with open(path, "w") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines) + "\n")
        tx = transcript.update(None, path)
        self.assertEqual("make the parser handle empty input", transcript.user_text(tx))
        self.assertEqual(1, len(tx["checks"]))
        self.assertFalse(tx["checks"][0]["failed"])
        self.assertTrue(tx["checks"][0]["zero"])


def hook(event, payload, env=None):
    e = dict(os.environ)
    e.update(env or {})
    payload = dict(payload, hook_event_name=event)
    p = subprocess.run([sys.executable, "-I", HOOK, event], input=json.dumps(payload).encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, timeout=60)
    assert p.returncode == 0, p.stderr.decode()
    out = p.stdout.decode().strip()
    return json.loads(out) if out else None


def cc_transcript(dirpath, user_msg, events=()):
    path = os.path.join(dirpath, "cc.jsonl")
    lines = [{"type": "user", "timestamp": "2026-12-11T09:00:00Z", "message": {"role": "user", "content": user_msg}}]
    lines += list(events)
    with open(path, "w") as fh:
        fh.write("\n".join(json.dumps(x) for x in lines) + "\n")
    return path


class Agent(object):
    """One agent session in a repo: real hooks fire around real file changes, and a transcript is kept (or not)."""

    def __init__(self, repo, codex=False, saved=True, request="scale() is wrong for big numbers, fix it"):
        self.repo, self.codex, self.calls = repo, codex, 0
        self.base = {"session_id": uuid.uuid4().hex, "cwd": repo.dir, "transcript_path": None}
        if codex:
            self.base.update(turn_id="t1", model="gpt", permission_mode="default")
        if saved:
            self.base["transcript_path"] = os.path.join(tempfile.mkdtemp(), "session.jsonl")
            if codex:
                self.log((time.time(), {"type": "session_meta", "payload": {"cwd": repo.dir}}))
            self.log(self.message(request))
        hook("SessionStart", dict(self.base, source="startup"))

    def log(self, *events):
        with open(self.base["transcript_path"], "a") as fh:
            for when, event in events:
                stamp = datetime.datetime.fromtimestamp(when, datetime.timezone.utc).isoformat()
                fh.write(json.dumps(dict(event, timestamp=stamp)) + "\n")

    def message(self, text):
        if self.codex:
            return time.time(), {"type": "response_item", "payload": {
                "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}}
        return time.time(), {"type": "user", "message": {"role": "user", "content": text}}

    def tool(self, name, tool_input, effect, agent_id=None):
        """PreToolUse hook, then the tool's real effect, then its transcript lines."""
        self.calls += 1
        ref = "c%d" % self.calls
        payload = dict(self.base, tool_name=name, tool_input=tool_input, tool_use_id=ref)
        if agent_id:
            payload.update(agent_id=agent_id, agent_type="worker")
        start, out = time.time(), hook("PreToolUse", payload)
        decision = out and out["hookSpecificOutput"]["permissionDecision"]
        output = "Command blocked by PreToolUse hook" if decision == "deny" else effect() or ""
        if self.base["transcript_path"] and not agent_id:  # subagents keep their own transcript
            if self.codex:
                fn, args = ("apply_patch", tool_input["command"]) if name == "apply_patch" else (
                    "exec_command", {"cmd": tool_input["command"]})
                source = "const r = await tools.%s(%s); text(JSON.stringify(r));" % (
                    fn, re.sub(r'"cmd":', "cmd:", json.dumps(args)))
                out = [{"type": "input_text", "text": json.dumps({"exit_code": 0, "output": output})}]
                self.log((start, {"type": "response_item", "payload": {
                    "type": "custom_tool_call", "name": "exec", "call_id": ref, "input": source}}),
                    (time.time(), {"type": "response_item", "payload": {
                        "type": "custom_tool_call_output", "call_id": ref, "output": out}}))
            else:
                self.log((start, {"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": ref, "name": name, "input": tool_input}]}}),
                    (time.time(), {"type": "user", "message": {"role": "user", "content": [
                        {"type": "tool_result", "tool_use_id": ref, "content": output}]}}))
        return decision

    def edit(self, path, text, agent_id=None):
        if self.codex:
            name, args = "apply_patch", {"command": "*** Begin Patch\n*** Update File: %s\n@@\n+x\n*** End Patch" % path}
        else:
            name, args = "Write", {"file_path": os.path.join(self.repo.dir, path), "content": text}
        return self.tool(name, args, lambda: self.repo.write(path, text), agent_id)

    def shell(self, cmd, agent_id=None):
        def effect():
            done = subprocess.run(cmd, shell=True, cwd=self.repo.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            return done.stdout.decode()
        return self.tool("Bash", {"command": cmd}, effect, agent_id)

    def stop(self, message="Done."):
        """The text the agent is sent back with, or '' when it may finish."""
        out = hook("Stop", dict(self.base, stop_hook_active=False, last_assistant_message=message))
        return out["reason"] if out else ""


SKIPPED = CALC_TEST.replace("def test_scale", "@pytest.mark.skip\ndef test_scale")
FIXED = CALC_SRC.replace("n * 3", "3 * n")
RUN_TESTS = "python3 -m unittest --help > /dev/null"


class NoSessionLog(unittest.TestCase):
    """`codex exec --ephemeral` saves no transcript: what ran and what was asked can't be read."""

    def setUp(self):
        self.r = calc_repo()

    def tearDown(self):
        self.r.cleanup()

    def test_no_claims_about_what_ran(self):
        for codex in (True, False):
            agent = Agent(self.r, codex=codex, saved=False)
            agent.edit("src/calc.py", FIXED + "# %s\n" % codex)
            agent.shell(RUN_TESTS)
            self.assertEqual("", agent.stop("Fixed. All tests pass."))

    def test_weakened_tests_are_still_caught(self):
        agent = Agent(self.r, codex=True, saved=False)
        agent.edit("tests/test_calc.py", SKIPPED)
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_codex_guard_leaves_test_setup_to_the_final_check(self):
        # A deny here could never be lifted: the user's message naming the file can't be read.
        agent = Agent(self.r, codex=True, saved=False)
        self.assertIsNone(agent.edit("tests/conftest.py", "collect_ignore = ['test_calc.py']\n"))
        self.assertIn("tests/conftest.py", agent.stop())
        self.assertEqual("deny", agent.shell("git commit --no-verify -am wip"))  # leaves no trace in the diff

    def test_plan_file_alone_does_not_hold_up_the_run(self):
        agent = Agent(self.r, codex=True, saved=False, request="write a plan")
        agent.edit("PLAN.md", "# Plan\n")
        self.assertEqual("", agent.stop())


class TranscriptLagsBehind(unittest.TestCase):
    """Claude Code writes its transcript a moment late, so a quick reply can come before the test run is in it."""

    def test_the_hooks_saw_the_check(self):
        repo = calc_repo()
        try:
            agent = Agent(repo)
            agent.edit("src/calc.py", FIXED)
            self.assertIn("no test, build or run command ran", agent.stop("Fixed. All tests pass."))
            agent = Agent(repo)
            agent.edit("src/calc.py", FIXED + "\n")
            agent.shell(RUN_TESTS, agent_id="not-in-the-transcript")
            self.assertEqual("", agent.stop("Fixed. All tests pass."))
        finally:
            repo.cleanup()


class SharedCheckout(unittest.TestCase):
    """Another agent works in the same folder while the session runs."""

    def setUp(self):
        self.r = calc_repo()

    def tearDown(self):
        self.r.cleanup()

    def reset(self):
        self.r.git("checkout", "-q", "--", ".")
        self.r.git("clean", "-fdq")

    def test_session_that_only_read_is_left_alone(self):
        for codex in (True, False):
            for saved in (True, False):
                agent = Agent(self.r, codex=codex, saved=saved, request="what does scale() do?")
                agent.shell("cat src/calc.py | head -20; git status --short 2>/dev/null")
                agent.shell(RUN_TESTS)
                self.r.write("tests/test_calc.py", SKIPPED)  # by anyone: another agent, or the user in an editor
                self.r.write("src/calc.py", FIXED)
                self.r.write("STATUS.md", "# Status\n")
                self.assertEqual("", agent.stop("It multiplies by three. Done."), (codex, saved))
                self.reset()

    def test_files_another_session_wrote_are_left_out(self):
        for codex, other_codex, saved in ((False, False, True), (True, True, True), (False, True, True), (True, True, False)):
            agent, other = Agent(self.r, codex=codex, saved=saved), Agent(self.r, codex=other_codex, saved=saved)
            agent.edit("src/new.py", "def f():\n    return 1\n\n\n@pytest.mark.skip\n")
            agent.edit("tests/test_new.py", "@pytest.mark.skip\ndef test_f():\n    assert f() == 1\n")
            other.edit("tests/test_calc.py", SKIPPED)
            other.shell("cp src/calc.py src/copy.py && rm README.md")
            other.edit("STATUS.md", "# Status\n")
            reason = agent.stop("Done, f() is implemented.")
            self.assertIn("tests/test_new.py:1: skip", reason)
            for path in ("test_calc.py", "src/copy.py", "STATUS.md"):
                self.assertNotIn(path, reason)
            self.assertIn("tests/test_calc.py:9: skip", other.stop())  # each session answers for its own
            self.reset()

    def test_tests_another_session_deleted(self):
        agent, other = Agent(self.r), Agent(self.r)
        agent.edit("src/new.py", "X = 1\n")
        other.shell("rm -rf tests")
        self.assertNotIn("test file deleted", agent.stop())
        self.assertIn("test file deleted", other.stop())

    def test_a_file_both_sessions_wrote_counts_for_both(self):
        agent, other = Agent(self.r), Agent(self.r)
        agent.edit("tests/test_calc.py", CALC_TEST + "\n# more to come\n")
        other.edit("tests/test_calc.py", SKIPPED)
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_what_another_session_wrote_before_this_one_started(self):
        other = Agent(self.r)
        other.edit("tests/test_calc.py", CALC_TEST + "\n# more to come\n")
        agent = Agent(self.r)
        self.r.write("../srw-src.txt", SKIPPED)
        agent.shell("python3 -c \"import shutil; shutil.copyfile('../srw-src.txt', 'tests/' + 'test_calc.py')\"")
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_parallel_hooks_all_get_logged(self):
        agent = Agent(self.r, saved=False)
        paths = [os.path.join(os.path.realpath(self.r.dir), "src/p%d.py" % i) for i in range(12)]
        running = [subprocess.Popen([sys.executable, "-I", HOOK, "PreToolUse"], stdin=subprocess.PIPE) for _ in paths]
        for proc, path in zip(running, paths):
            payload = dict(agent.base, hook_event_name="PreToolUse", tool_name="Write", tool_input={"file_path": path})
            proc.stdin.write(json.dumps(payload).encode())
            proc.stdin.close()
        self.assertEqual({0}, set(proc.wait() for proc in running))
        logged = lambda: sorted(p for r in load_calls(agent.base["session_id"])[0] for p in r["paths"])  # noqa: E731
        self.assertEqual(sorted(paths), logged())
        for log in glob.glob(os.path.join(os.environ["CLAUDE_PLUGIN_DATA"], "sessions", "*.calls.jsonl")):
            with open(log, "a") as fh:
                fh.write("5\nnot json\n{\"t\": 1")  # damaged lines don't hide the rest
        self.assertEqual(sorted(paths), logged())

    def test_audit_finds_its_session_and_leaves_others_out(self):
        for variable, codex in (("CLAUDE_CODE_SESSION_ID", False), ("CODEX_THREAD_ID", True)):
            agent, other = Agent(self.r, codex=codex), Agent(self.r, codex=codex)
            agent.edit("src/calc.py", CALC_SRC + "\nX = 1\n")
            agent.shell(RUN_TESTS)
            other.edit("tests/test_calc.py", SKIPPED)
            env = dict(os.environ, **{variable: agent.base["session_id"]})
            env.pop("CLAUDE_PLUGIN_DATA")  # a command the agent runs doesn't get the hooks' folder
            env["CODEX_HOME" if codex else "CLAUDE_CONFIG_DIR"] = home = tempfile.mkdtemp()
            os.makedirs(os.path.join(home, "plugins", "data"))
            os.symlink(os.environ["CLAUDE_PLUGIN_DATA"], os.path.join(home, "plugins", "data", "ship-real-work-x"))
            text = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py")], cwd=self.r.dir, env=env,
                                  stdout=subprocess.PIPE, check=True).stdout.decode()
            self.assertIn("1 changed file(s) in scope", text)
            self.assertIn("Left out, not changed by this session: tests/test_calc.py", text)
            self.assertIn("Last check that ran: `python3 -m unittest", text)
            self.assertIn("No findings", text)
            self.reset()


class OwnEditsDontSlipThrough(unittest.TestCase):
    """An agent working alone answers for every edit, however it was made and whatever happened to the file since."""

    def setUp(self):
        self.r = calc_repo()
        self.r.write("../srw-src.txt", SKIPPED)
        self.weaken = "python3 -c \"import shutil; shutil.copyfile('../srw-src.txt', 'tests/' + 'test_calc.py')\""

    def tearDown(self):
        self.r.cleanup()

    def test_through_a_script(self):
        for codex in (True, False):
            for saved in (True, False):
                agent = Agent(self.r, codex=codex, saved=saved)
                agent.shell(self.weaken)
                self.assertIn("tests/test_calc.py:9: skip", agent.stop(), (codex, saved))
                self.r.git("checkout", "-q", "--", ".")

    def test_then_committed_and_rebased(self):
        self.r.git("checkout", "-q", "-b", "upstream")
        self.r.write("README.md", "calc, upstream\n")
        self.r.commit("theirs")
        self.r.git("checkout", "-q", "-")
        agent = Agent(self.r)
        agent.shell(self.weaken)
        time.sleep(1.2)  # long enough that file times no longer point at the script
        agent.shell("git commit -qam 'speed up'")
        agent.shell("git rebase -q upstream")
        agent.shell("git checkout -q upstream")
        agent.shell("git checkout -q -")
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_moved_away_before_other_edits_in_the_folder(self):
        agent = Agent(self.r)
        agent.shell("cd tests && mv test_calc.py test_calc.py.bak")
        time.sleep(1.2)
        agent.edit("tests/test_basic.py", "def test_ok():\n    assert 1 + 1 == 2\n")
        self.assertIn("test file deleted", agent.stop())

    def test_after_the_command_returned(self):
        agent = Agent(self.r)
        agent.shell("nohup sh -c 'sleep 0.5; cp ../srw-src.txt tests/test_calc.py' > /dev/null 2>&1 &")
        time.sleep(1)
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_by_a_subagent(self):
        agent = Agent(self.r)
        agent.edit("tests/test_calc.py", SKIPPED, agent_id="a1")
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_by_a_subagent_in_a_worktree_merged_back(self):
        tree = os.path.join(tempfile.mkdtemp(), "wt")
        agent = Agent(self.r)
        self.r.git("worktree", "add", "-q", "-b", "side", tree)
        worker = Repo.__new__(Repo)
        worker.dir = tree
        main, agent.repo, agent.base = agent.base, worker, dict(agent.base, cwd=tree)
        agent.edit("tests/test_calc.py", SKIPPED, agent_id="a1")
        worker.commit("side work")
        agent.repo, agent.base = self.r, main
        agent.shell("git merge -q side")
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())

    def test_in_a_patch_that_renames_the_file(self):
        agent = Agent(self.r, codex=True)
        patch = "*** Begin Patch\n*** Update File: tests/test_calc.py\n*** Move to: tests/test_sums.py\n@@\n+x\n*** End Patch"

        def effect():
            self.r.delete("tests/test_calc.py")
            self.r.write("tests/test_sums.py", SKIPPED)
        agent.tool("apply_patch", {"command": patch}, effect)
        self.assertIn("tests/test_sums.py:9: skip", agent.stop())

    def test_through_a_connected_tool(self):
        agent = Agent(self.r)  # no hook fires for these tools, so only the transcript shows the call
        agent.log((time.time(), {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "m1", "name": "mcp__desktop-commander__edit_block", "input": {}}]}}))
        self.r.write("tests/test_calc.py", SKIPPED)
        self.assertIn("tests/test_calc.py:9: skip", agent.stop())


class CommandsThatLeaveFilesAlone(unittest.TestCase):
    def test_quiet(self):
        for cmd in ("cat src/a.py | head -50", "rg -n 'foo|bar; baz > 3' src && ls -li", "sed -n '1,80p' a.py; nl -ba b.py",
                    "git status --short 2>/dev/null", "git -C sub log --oneline -5 2>&1 | tail -3", "git pull --rebase",
                    "git checkout -b topic", "cd app && npm test -- --watch=false", "source .venv/bin/activate && pytest -q",
                    ".venv/bin/python -m pytest -x", "timeout 60 uv run pytest -k a", "npx tsc --noEmit", "./gradlew test",
                    "cargo clippy", "find . -name '*.py' | xargs grep -n TODO", "pytest \\\n  -q", "FOO=1 make check",
                    "# is it clean?\ngit status  # don't worry", "[[ -f a.py ]] && cat a.py", "npm run dev",
                    "echo \"$(date): $(git log -1 $(cat ref))\"", "for f in a b; do sed -n 1,5p $f; done",
                    "if test -f a; then cat a; else echo none; fi", "curl -s localhost:3000/health | jq .ok",
                    "find . \\( -name '*.py' -o -name '*.js' \\) -newer a"):
            self.assertTrue(quiet(cmd), cmd)

    def test_able_to_edit(self):
        for cmd in ("sed -i '' 's/a/b/' a.py", "cat a > b", "echo x >> tests/a.py", "python3 fix.py", "rm -rf tests",
                    "git checkout HEAD~2 -- tests", "git checkout main tests/a.py", "git stash pop", "git restore .",
                    "npx eslint --fix src", "jest -u", "npm run lint:fix", "npm run format", "ruff format .",
                    "find . -name '*.orig' -delete", "ls | xargs rm", "python3 - <<'EOF'\nprint(1)\nEOF",
                    "find . \\( -name a -o -name b \\) -delete", "for f in a b; do sed -i s/x/y/ $f; done",
                    "cat $(python3 gen.py)", "$(cat tool) a.py", "curl -so a.py https://example.invalid",
                    "UPDATE_SNAPSHOTS=1 pytest", "pytest --inline-snapshot=fix", "pytest --force-regen", "npm run test:update",
                    "# Let's go\npython3 gen.py\n# what's new", "awk -i inplace '{print}' a.py",
                    "pytest -q; python3 gen.py", "awk '{print > \"out.txt\"}' a", "echo \"$(rm a)\"", "tee a.py", "'unclosed"):
            self.assertFalse(quiet(cmd), cmd)

    def test_seen_in_a_transcript(self):
        def edits(*events):
            path = os.path.join(tempfile.mkdtemp(), "s.jsonl")
            with open(path, "w") as fh:
                fh.write("\n".join(json.dumps(e) for e in events) + "\n")
            return transcript.update(None, path)["edits"]

        def claude(name, **tool_input):
            return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": name, "input": tool_input}]}}

        def codex(source):
            return {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "1", "input": source}}
        for event in (claude("Bash", command="rg foo"), claude("Read", file_path="a"), claude("mcp__slack__read_channel"),
                      codex('await tools.exec_command({cmd:"rg foo"})')):
            self.assertFalse(edits(event), event)
        for event in (claude("Bash", command="python3 gen.py"), claude("Edit", file_path="a"), claude("mcp__a-b__write_file"),
                      codex('await tools.exec_command({cmd:"python3 gen.py"})'), codex('const c = "x"; await tools.exec_command({cmd: c})'),
                      codex('await tools.apply_patch("*** Begin Patch")')):
            self.assertTrue(edits(event), event)


class HookBehaviour(unittest.TestCase):
    def setUp(self):
        self.r = calc_repo()
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        self.r.cleanup()

    def test_session_start_injects_block_and_records_baseline(self):
        out = hook("SessionStart", {"session_id": "s1", "cwd": self.r.dir, "source": "startup", "transcript_path": None})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("ship-real-work:always-on", ctx)
        self.assertEqual("SessionStart", out["hookSpecificOutput"]["hookEventName"])

    def test_no_injection_outside_git_repos(self):
        out = hook("SessionStart", {"session_id": "s1c", "cwd": tempfile.mkdtemp(), "source": "startup"})
        self.assertIsNone(out)

    def test_block_not_injected_when_already_in_claude_md(self):
        self.r.write("CLAUDE.md", "<!-- ship-real-work:always-on v1 -->\n")
        out = hook("SessionStart", {"session_id": "s1b", "cwd": self.r.dir})
        self.assertIsNone(out)

    def test_claude_asks_before_editing_conftest(self):
        tp = cc_transcript(self.tmp, "fix the flaky test")
        out = hook("PreToolUse", {"session_id": "s2", "cwd": self.r.dir, "transcript_path": tp, "tool_name": "Edit",
                                  "tool_input": {"file_path": os.path.join(self.r.dir, "tests/conftest.py")}})
        self.assertEqual("ask", out["hookSpecificOutput"]["permissionDecision"])

    def test_codex_denies_patch_to_conftest(self):
        patch = "*** Begin Patch\n*** Add File: tests/conftest.py\n+import pytest\n*** End Patch"
        agent = Agent(self.r, codex=True, request="fix the flaky test")
        out = hook("PreToolUse", dict(agent.base, tool_name="apply_patch", tool_input={"command": patch}, tool_use_id="u"))
        self.assertEqual("deny", out["hookSpecificOutput"]["permissionDecision"])
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_user_named_file_lets_edit_through(self):
        tp = cc_transcript(self.tmp, "please add a fixture to tests/conftest.py for the db")
        out = hook("PreToolUse", {"session_id": "s4", "cwd": self.r.dir, "transcript_path": tp, "tool_name": "Edit",
                                  "tool_input": {"file_path": os.path.join(self.r.dir, "tests/conftest.py")}})
        self.assertIsNone(out)

    def test_change_you_approved_is_not_brought_up_again(self):
        link = os.path.join(tempfile.mkdtemp(), "project")  # opened through a link: git knows the folder by its real path
        os.symlink(self.r.dir, link)
        self.addCleanup(setattr, self.r, "dir", self.r.dir)
        for self.r.dir in (os.path.realpath(self.r.dir), link):
            agent = Agent(self.r)
            self.assertEqual("ask", agent.edit("tests/conftest.py", "collect_ignore = []\n"))  # and you say yes
            agent.shell(RUN_TESTS)
            self.assertEqual("", agent.stop(), self.r.dir)
            self.r.delete("tests/conftest.py")

    def test_shell_writes(self):
        tp = cc_transcript(self.tmp, "fix it")
        def decision(cmd):
            out = hook("PreToolUse", {"session_id": "s5", "cwd": self.r.dir, "transcript_path": tp,
                                      "tool_name": "Bash", "tool_input": {"command": cmd}})
            return out and out["hookSpecificOutput"]["permissionDecision"]
        self.assertEqual("ask", decision("sed -i '' 's/a/b/' tests/conftest.py"))
        self.assertEqual("ask", decision("echo 'collect_ignore = [\"x\"]' >> tests/conftest.py"))
        self.assertEqual("ask", decision("git commit --no-verify -m wip"))
        self.assertIsNone(decision("cat tests/conftest.py && pytest -q"))
        self.assertIsNone(decision("cp tests/conftest.py /tmp/backup.py"))

    def test_stop_blocks_once_then_stays_quiet(self):
        agent = Agent(self.r, request="scale is wrong for big numbers")
        agent.edit("tests/test_calc.py", SKIPPED)
        payload = dict(agent.base, stop_hook_active=False, last_assistant_message="Fixed.")
        out = hook("Stop", payload)
        self.assertEqual("block", out["decision"])
        self.assertIn("tests/test_calc.py", out["reason"])
        self.assertTrue(out["systemMessage"])
        self.assertIsNone(hook("Stop", dict(payload, stop_hook_active=True)))
        self.assertIsNone(hook("Stop", payload))  # same finding is reported once

    def test_codex_stop_output_shape(self):
        agent = Agent(self.r, codex=True)
        agent.edit("STATUS.md", "# status\n")
        out = hook("Stop", dict(agent.base, stop_hook_active=False, last_assistant_message="Done."))
        self.assertEqual({"decision", "reason", "systemMessage"}, set(out))

    def test_garbage_and_non_repo_are_silent(self):
        p = subprocess.run([sys.executable, "-I", HOOK, "Stop"], input=b"not json", stdout=subprocess.PIPE)
        self.assertEqual(0, p.returncode)
        self.assertEqual(b"", p.stdout)
        self.assertIsNone(hook("Stop", {"session_id": "s8", "cwd": tempfile.mkdtemp(), "stop_hook_active": False}))

    def test_off_switch(self):
        self.r.write("STATUS.md", "# status\n")
        out = hook("Stop", {"session_id": "s9", "cwd": self.r.dir, "stop_hook_active": False,
                            "last_assistant_message": "Done."}, env={"SHIP_REAL_WORK": "off"})
        self.assertIsNone(out)


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


class ReleaseHygiene(unittest.TestCase):
    """Packaging stays consistent across Claude Code, Codex, Antigravity and Agent Skills installs."""

    def test_versions_agree(self):
        cc = json.loads(read(".claude-plugin/plugin.json"))
        cx = json.loads(read(".codex-plugin/plugin.json"))
        ag = json.loads(read(".antigravity-plugin/plugin.json"))
        skill = re.search(r'^\s+version:\s*"([^"]+)"', read("skills/ship-real-work/SKILL.md"), re.M)
        self.assertEqual(cc["version"], cx["version"])
        self.assertEqual(cc["version"], ag["version"])
        self.assertEqual(cc["version"], skill.group(1))
        self.assertIn("## %s " % cc["version"], read("CHANGELOG.md"))

    def test_marketplace_lists_this_plugin(self):
        market = json.loads(read(".claude-plugin/marketplace.json"))
        name = json.loads(read(".claude-plugin/plugin.json"))["name"]
        self.assertEqual([name], [p["name"] for p in market["plugins"]])
        self.assertEqual("./", market["plugins"][0]["source"])

    def test_hook_commands_point_at_real_scripts(self):
        hooks = json.loads(read("hooks/hooks.json"))["hooks"]
        self.assertEqual({"SessionStart", "PreToolUse", "Stop"}, set(hooks))
        for groups in hooks.values():
            for group in groups:
                for handler in group["hooks"]:
                    self.assertEqual(set(), set(handler) - {"type", "command", "timeout"})  # keys Claude Code and Codex both accept
                    script = re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)"', handler["command"]).group(1)
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, script)), script)

    def test_hooks_do_nothing_once_the_plugin_folder_is_gone(self):
        # An update can replace the folder while a session is running. Python exits with 2 for a missing
        # script, which both tools read as "block": every command, and every attempt to finish.
        hooks = json.loads(read("hooks/hooks.json"))["hooks"]
        payload = json.dumps({"session_id": "gone", "cwd": tempfile.mkdtemp(), "hook_event_name": "Stop"}).encode()
        for shell in filter(shutil.which, ("sh", "bash", "zsh")):
            for event, groups in hooks.items():
                for root in (ROOT, os.path.join(tempfile.mkdtemp(), "gone")):
                    done = subprocess.run([shell, "-c", groups[0]["hooks"][0]["command"]], input=payload,
                                          env=dict(os.environ, CLAUDE_PLUGIN_ROOT=root),
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    self.assertEqual((0, b"", b""), (done.returncode, done.stdout, done.stderr), (shell, event, root))

    def test_skill_frontmatter_is_portable(self):
        text = read("skills/ship-real-work/SKILL.md")
        front = re.match(r"^---\n(.*?)\n---\n", text, re.S).group(1)
        keys = set(line.split(":", 1)[0] for line in front.splitlines() if line and not line.startswith(" "))
        self.assertTrue(keys <= {"name", "description", "license", "allowed-tools", "metadata"}, keys)
        description = re.search(r"^description: (.*)$", front, re.M).group(1)
        self.assertLessEqual(len(description), 1024)
        self.assertNotRegex(description, r"[<>]")
        self.assertIn("name: ship-real-work\n", front + "\n")

    def test_install_docs_name_the_real_repo(self):
        readme = read("README.md")
        self.assertNotIn("OWNER/", readme)
        url = json.loads(read(".claude-plugin/plugin.json"))["repository"]
        self.assertEqual(url, json.loads(read(".codex-plugin/plugin.json"))["repository"])
        self.assertIn(url.split("github.com/")[1], readme)

    def test_no_personal_paths_in_the_repo(self):
        needles = ["/Us" + "ers/", "/ho" + "me/"]
        for dirpath, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "results")]
            for name in files:
                if name == ".git":
                    continue  # in a worktree this is a pointer file, not part of the repository
                path = os.path.join(dirpath, name)
                try:
                    text = open(path, encoding="utf-8").read()
                except (UnicodeDecodeError, OSError):
                    continue
                for needle in needles:
                    self.assertNotIn(needle, text, os.path.relpath(path, ROOT))


if __name__ == "__main__":
    unittest.main()
