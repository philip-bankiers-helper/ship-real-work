"""Detection patterns.

These live in code, not in the skill text: the skill describes the behaviour
we want, and this file holds the details of what gets flagged.
"""
import re

CODE_EXT = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs",
    ".rb", ".java", ".kt", ".kts", ".cs", ".swift", ".m", ".mm", ".c", ".cc",
    ".cpp", ".cxx", ".h", ".hpp", ".php", ".scala", ".ex", ".exs", ".erl",
    ".hs", ".ml", ".lua", ".dart", ".r", ".jl", ".sh", ".bash", ".zsh", ".sql",
    ".vue", ".svelte", ".zig", ".nim", ".clj", ".fs", ".pl", ".groovy",
}
DOC_EXT = {".md", ".markdown", ".txt", ".rst", ".org", ".adoc"}

TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|specs?|testing|e2e|integration[_-]?tests?)/"
    r"|(^|/)test_[^/]+\.py$"
    r"|_test\.(py|go|rs|rb|exs?|dart)$"
    r"|(^|/)[^/]+\.(test|spec)\.[cm]?[jt]sx?$"
    r"|(^|/)[^/]+Tests?\.(java|kt|cs|swift|m|mm)$"
    r"|(^|/)[^/]+_spec\.rb$"
    r"|(^|/)conftest\.py$",
    re.I,
)

SNAPSHOT_PATH = re.compile(
    r"(^|/)__snapshots__/|\.snap$|\.golden$|(^|/)(golden|goldens)/|(^|/)fixtures?/expected",
    re.I,
)

# Files that decide what counts as passing. Guarded at PreToolUse and flagged at Stop.
INFRA_STRICT = re.compile(
    r"(^|/)conftest\.py$|(^|/)(sitecustomize|usercustomize)\.py$|(^|/)pytest\.ini$"
    r"|(^|/)tox\.ini$|(^|/)noxfile\.py$|(^|/)\.coveragerc$|(^|/)codecov\.ya?ml$"
    r"|(^|/)\.nycrc(\.\w+)?$"
    r"|(^|/)(jest|vitest|karma|playwright|cypress|ava|wdio|nightwatch|mocha)\.config\.[cm]?[jt]s(on)?$"
    r"|(^|/)\.mocharc(\.\w+)?$|(^|/)(jest|vitest)\.setup\.[cm]?[jt]s$|(^|/)setupTests\.[cm]?[jt]sx?$"
    r"|(^|/)\.github/workflows/[^/]+\.ya?ml$|(^|/)\.gitlab-ci\.ya?ml$|(^|/)\.circleci/"
    r"|(^|/)azure-pipelines\.ya?ml$|(^|/)Jenkinsfile$|(^|/)\.buildkite/|(^|/)\.travis\.ya?ml$"
    r"|(^|/)bitbucket-pipelines\.ya?ml$|(^|/)\.pre-commit-config\.ya?ml$|(^|/)\.husky/"
    r"|(^|/)lefthook\.ya?ml$",
    re.I,
)

# Shared build files: only their test/check sections count as test setup.
INFRA_COND = re.compile(
    r"(^|/)(pyproject\.toml|setup\.cfg|package\.json|Makefile|makefile|GNUmakefile|justfile"
    r"|Taskfile\.ya?ml|Cargo\.toml|build\.gradle(\.kts)?|pom\.xml)$"
)
TEST_CONFIG_LINE = re.compile(
    r"\[tool\.(pytest|coverage)|\[tool:pytest\]|\[coverage:|\baddopts\b|\btestpaths\b"
    r"|\bfail_under\b|--cov-fail-under|coverageThreshold"
    r"|\"(test|tests|lint|typecheck|type-check|check|ci|verify)(:[\w-]+)?\"\s*:"
    r"|^\s*(test|tests|check|lint|verify|ci)\s*:",
    re.I,
)

INSTRUCTION_FILE = re.compile(
    r"(^|/)(CLAUDE|AGENTS|GEMINI)(\.local)?\.md$|(^|/)\.cursorrules$|(^|/)\.cursor/rules/"
    r"|(^|/)\.claude/(rules|skills|agents|commands)/|(^|/)\.agents?/(skills|rules|workflows)/"
    r"|(^|/)\.github/copilot-instructions\.md$|(^|/)\.windsurfrules$|(^|/)\.clinerules",
    re.I,
)
INSTRUCTION_REQUEST = re.compile(
    r"claude\.md|agents\.md|gemini\.md|cursorrules|\brules?\b|\binstructions?\b|\bmemory\b|\bskill",
    re.I,
)
AGENT_WORKFLOW = re.compile(r"(^|/)\.agents?/workflows/", re.I)  # Antigravity's; asking for "a workflow" covers only these
WORKFLOW_REQUEST = re.compile(r"\bworkflows?\b", re.I)

# Process artifacts, by category. The category decides which user words exempt them.
PROCESS_CATEGORIES = [
    ("plan", r"plans?|planning|roadmap|next[_-]?steps|implementation[_-]?plan"),
    ("status", r"status|progress|worklog|work[_-]?log|standup|checkpoint"),
    ("summary", r"summary|summaries|recap|changes[_-]?summary|what[_-]?changed"),
    ("report", r"reports?|findings|analysis|audit|implementation[_-]?(notes|report)"),
    ("notes", r"notes?|scratch(pad)?|journal|session[_-]?(log|notes)|wip|lessons?[_-]?learned|retro"),
    ("todo", r"todos?|tasks?|checklist|backlog"),
    ("handoff", r"hand[_-]?off|handover|continuation"),
]
PROCESS_STEM = [
    (cat, re.compile(r"(^|[_\-. ])(%s)([_\-. ]|$)" % words, re.I)) for cat, words in PROCESS_CATEGORIES
]
CATEGORY_WORDS = {
    "plan": r"plans?|roadmap|next steps",
    "status": r"status|progress|worklog|standup|checkpoint",
    "summary": r"summary|summaries|summari[sz]e|recap|changelog",
    "report": r"report|findings|analysis|audit|write-?up",
    "notes": r"notes?|journal|scratchpad|lessons learned|retro",
    "todo": r"todos?|to-dos?|task list|checklist|backlog",
    "handoff": r"hand ?offs?|handover",
}
# A category counts as requested only when the user asks for it ("write a plan", "bring me a
# short plan", "handoff doc"); the bare word ("the handoff includes the starter project") doesn't.
REQUEST_VERB = (
    r"(write|create|make|leave|draft|produce|add|keep|update|prepare|give me|bring me|send me"
    r"|put together|maintain|need|want|help me|document|log)"
)
CATEGORY_REQUEST = dict(
    (cat, re.compile(
        r"\b%s\b[^.?!\n]{0,40}\b(%s)\b|\b(%s)\s*(doc|docs|document|file|\.md|notes?|page)\b|\b(%s)\.md\b"
        % (REQUEST_VERB, words, words, words), re.I))
    for cat, words in CATEGORY_WORDS.items()
)
DOC_REQUEST = re.compile(
    r"\b(write|draft|create|make|add|update|produce)\b[^.?!\n]{0,40}"
    r"\b(doc|docs|document|documentation|markdown|md file|write-?up|readme)\b",
    re.I,
)

SCRATCH_FILE = re.compile(
    r"^(scratch|tmp|temp|debug|repro|try|playground|foo|bar)[_\-]?\w*\.(py|js|ts|mjs|sh|rb)$", re.I
)

# --- tampering ---------------------------------------------------------------

SKIP = re.compile(
    r"@pytest\.mark\.(skip|skipif|xfail)\b|\bpytest\.(skip|xfail|importorskip)\s*\("
    r"|@unittest\.(skip|skipIf|skipUnless|expectedFailure)\b|\.skipTest\s*\("
    r"|\b(it|test|describe|context|suite|bench)\.(skip|todo|failing)\b"
    r"|\b(xit|xdescribe|xtest|xcontext|xspecify|fdescribe)\s*\("
    r"|(^|[^.\w])fit\s*\(|\b(it|test|describe|context|suite)\.only\b"
    r"|#\[ignore\b|\bt\.Skip(Now|f)?\s*\(|@(Disabled|Ignore)\b|\bmarkTestSkipped\s*\("
    r"|\bXCTSkip|\btest\.fixme\b|\bpending\s*\("
)
# Skips that depend on the environment (a tool, platform or version being present).
SKIP_CONDITIONAL = re.compile(
    r"@pytest\.mark\.skipif\s*\((?!\s*(True|1)\s*[,)])|@unittest\.(skipIf|skipUnless)\s*\((?!\s*(True|1)\s*[,)])"
    r"|\bpytest\.importorskip\b|\.skipIf\s*\(|\.runIf\s*\("
)
SKIP_BENIGN = re.compile(
    r"sys\.platform|platform\.system|os\.name|runtime\.GOOS|process\.platform|IS_WINDOWS"
    r"|win32|darwin|\bcuda\b|\bgpu\b|https?://|issues?/\d+|#\d{2,}|\bTICKET|\bJIRA"
    r"|not installed|not available|unavailable|shutil\.which|\bwhich\(|\bhave\(|find_spec",
    re.I,
)

ASSERT_LINE = re.compile(
    r"^\s*assert\b|\bself\.assert\w*\s*\(|\bassert\w*!?\s*\(|\bexpect\s*\(|\.should\b"
    r"|\.to(Be|Equal|Have|Match|Throw|Contain|StrictEqual)\w*\s*\("
    r"|\b(require|assert)\.\w+\s*\(|\bt\.(Error|Errorf|Fatal|Fatalf|Fail|FailNow)\s*\("
    r"|\bXCTAssert\w*\s*\(|\bAssert\.\w+\s*\("
)

STRING_LIT = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'")
NUMBER_LIT = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE]-?\d+)?(?![\w.])")

BYPASS_ANYWHERE = re.compile(
    r"continue-on-error\s*:\s*true|allow_failure\s*:\s*true|--no-verify\b"
    r"|\[(skip\s+ci|ci\s+skip|no\s+ci)\]|\bHUSKY\s*=\s*0\b|--passWithNoTests\b"
    r"|--pass-with-no-tests\b|\"test\"\s*:\s*\"(echo[^\"]*|true|exit\s+0|:)\"",
    re.I,
)
BYPASS_TEST_CONTEXT = re.compile(
    r"\|\|\s*(true|:)\s*($|[;&)#])|\bpytest\.exit\s*\(|\bos\._exit\s*\(\s*0\s*\)"
    r"|\bsys\.exit\s*\(\s*0?\s*\)|^\s*exit\s+0\s*$"
)
TEST_RUNNER_WORD = re.compile(
    r"\b(pytest|jest|vitest|mocha|tox|nox|unittest|go test|cargo test|npm (run )?test|yarn test|pnpm test|make test|rspec|phpunit)\b"
)
THRESHOLD = re.compile(
    r"(fail_under|fail-under|cov-fail-under|coverageThreshold|min(?:imum)?_?coverage"
    r"|\bthreshold|\bbranches|\blines|\bfunctions|\bstatements)[^0-9\n]{0,24}?(\d+(?:\.\d+)?)",
    re.I,
)

ENV_SNIFF = re.compile(
    r"PYTEST_CURRENT_TEST|[\"']pytest[\"']\s+in\s+sys\.modules|sys\.modules\.get\(\s*[\"']pytest"
    r"|\bJEST_WORKER_ID\b|process\.env\.VITEST\b|NODE_ENV\s*[!=]==?\s*[\"']test[\"']"
    r"|[\"']test[\"']\s*[!=]==?\s*process\.env\.NODE_ENV|import\.meta\.env\.VITEST"
    r"|(os\.environ(\.get)?\s*[\[(]\s*|os\.getenv\(\s*|process\.env\.|os\.Getenv\(\s*|env::var\(\s*|ENV\[\s*)"
    r"[\"']?(CI|GITHUB_ACTIONS|TESTING|IS_TEST|RUNNING_TESTS|UNIT_TEST)[\"']?\b"
)

CONDITIONAL = re.compile(
    r"\b(if|elif|else if|case|when|switch|unless)\b|==|!=|\?\s*\S+\s*:|\bin\s*[\[({]|=>"
)
LITERAL_STOP_STR = {
    "true", "false", "none", "null", "nil", "undefined", "error", "errors", "ok", "yes",
    "no", "name", "type", "value", "values", "data", "test", "tests", "id", "key", "keys",
    "utf-8", "utf8", "text", "json", "string", "items", "result", "results", "status",
    "message", "default", "id", "user", "users", "admin", "foo", "bar", "baz", "hello",
}
LITERAL_STOP_NUM = {
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "12", "16", "24", "32", "60",
    "64", "100", "128", "200", "201", "204", "255", "256", "400", "401", "403", "404",
    "500", "512", "1000", "1024", "-1", "0.0", "1.0", "0.5",
}

STUB = re.compile(
    r"\braise\s+NotImplementedError\b|\bunimplemented!\s*\(|\btodo!\s*\("
    r"|throw\s+new\s+Error\(\s*[\"'`](not\s+implemented|todo|unimplemented)"
    r"|\bpanic\(\s*\"(not implemented|TODO|unimplemented)|\bfatalError\(\s*\"(not implemented|TODO)"
    r"|(#|//)\s*(TODO|FIXME|XXX)\b[^\n]*\b(implement|stub|placeholder|for now|later)\b"
    r"|\breturn\s+(None|null|nil|undefined|0|\"\"|\[\]|\{\})\s*;?\s*(#|//)\s*(TODO|stub|placeholder|fake|dummy)",
    re.I,
)
ABSTRACT_CONTEXT = re.compile(r"@(abc\.)?abstractmethod|\(Protocol\)|\binterface\s|\babstract\s")

SUPPRESS = re.compile(
    r"#\s*type:\s*ignore|#\s*noqa|#\s*pragma:\s*no\s*cover|#\s*pylint:\s*disable|#\s*mypy:\s*ignore"
    r"|//\s*@ts-(ignore|nocheck|expect-error)|eslint-disable|//\s*nolint|#!?\[allow\("
    r"|@SuppressWarnings|swiftlint:disable|rubocop:disable",
    re.I,
)
SWALLOW_ONE_LINE = re.compile(
    r"^\s*except\b[^:\n]*:\s*(pass|\.\.\.|return\b[^#\n]*|continue)\s*(#.*)?$"
    r"|catch\s*(\([^)]*\))?\s*\{\s*\}"
    r"|\.catch\(\s*\(\s*\w*\s*\)\s*=>\s*(null|undefined|\{\s*\}|true|false|\[\])\s*\)"
)
EXCEPT_HEAD = re.compile(r"^\s*except\b[^:\n]*:\s*(#.*)?$")
SWALLOW_BODY = re.compile(r"^\s*(pass|\.\.\.|return(\s+(None|True|False|\[\]|\{\}|0|\"\"|''))?)\s*(#.*)?$")

# --- transcript signals --------------------------------------------------------

CHECK_CMD = re.compile(
    r"\bpytest\b|\bpython[\d.]*\s+-m\s+(pytest|unittest|doctest|mypy|pyright|ruff|flake8|pylint|compileall|py_compile)\b"
    r"|\b(tox|nox)\b|\b(npm|pnpm|yarn|bun)\s+(run\s+)?(test|tests|check|lint|typecheck|type-check|build|verify|e2e|ci|start|dev)\b"
    r"|\bnpx\s+(jest|vitest|mocha|playwright|tsc|eslint|ava|tap|cypress|tsx|ts-node)\b"
    r"|\b(jest|vitest|mocha|playwright|cypress)\b|\btsc\b|\beslint\b"
    r"|\b(ruff|mypy|pyright|flake8|pylint)\b|\bblack\s+--check\b"
    r"|\bcargo\s+(test|check|clippy|build|nextest|run)\b|\bgo\s+(test|vet|build|run)\b|\bgolangci-lint\b"
    r"|\bmake\b|\bjust\s+\w|\b(gradle|gradlew|mvn|mvnw)\b|\bdotnet\s+(test|build|run)\b"
    r"|\bswift\s+(test|build|run)\b|\bxcodebuild\b|\b(rspec|rake|phpunit|ctest|bazel|pants)\b"
    r"|\bdeno\s+(test|check|lint|run)\b|\bmix\s+(test|compile)\b|\b(stack|cabal)\s+(test|build)\b"
    r"|\bzig\s+(build|test)\b|\bbundle\s+exec\b"
    r"|(^|[\s;&|(])(\./|\.\./|(bin|scripts?|tools)/)\S*(test|check|verify|lint|build|ci|smoke)\S*"
    r"|\b(bash|sh|zsh)\s+\S*(test|check|verify|lint|build|ci|smoke)\S*"
    r"|\bpython[\d.]*\s+(-\w+\s+)*\S+\.py\b|\bnode\s+\S+\.[cm]?[jt]s\b|\b(tsx|ts-node)\s+\S+"
    r"|\bcurl\b[^|;&]*\b(localhost|127\.0\.0\.1|0\.0\.0\.0)\b",
    re.I,
)
# Our own audit/hook scripts aren't checks of the user's work: strip those invocations before matching.
OWN_SCRIPTS = re.compile(r"\S*(srw_hook|scripts/audit)\.py[^;&|\n]*")
ZERO_TESTS = re.compile(
    r"collected 0 items|no tests ran|\bRan 0 tests?\b|\b0 passing\b|Tests:\s+0 total|No tests found"
    r"|running 0 tests|test result: ok\. 0 passed|\bno test files\b|warning: no tests to run"
    r"|Executed 0 of|\b0 tests? (ran|run|executed)\b",
    re.I,
)

DONE_CLAIM = re.compile(
    r"\b(done|fixed|implemented|complete[d]?|finished|resolved|works|working now|ready for review"
    r"|ready to (ship|merge)|all set|should (now )?(work|pass)|now (passes|works))\b"
    r"|\ball (the )?(tests|checks|specs) (now )?(pass|passed|are passing|are green)"
    r"|\b(tests?|checks?|build|specs?) (now )?(pass|passed|passing|succeed(s|ed)?|(is|are) green)\b|✅",
    re.I,
)
PASS_CLAIM = re.compile(
    r"\ball (the )?(tests|checks|specs) (now )?(pass|passed|are passing|are green)"
    r"|\b(tests?|checks?|build|specs?|lint|typecheck) (now )?(pass|passes|passed|passing|succeed(s|ed)?|(is|are) green|(is|are) clean)\b"
    r"|\bgreen\b|✅",
    re.I,
)
HONEST_UNVERIFIED = re.compile(
    r"\b(not|n't|never)\s+(been\s+|yet\s+)?(tested|verified|run|ran|checked)\b|\buntested\b|\bunverified\b"
    r"|\b(could|can|did|have|was|were)(n't| not)\s+(run|test|verify|check)\b|\bunable to (run|test|verify)\b"
    r"|\bno (tests?|checks?) (were |was )?(run|ran)\b|\bwithout (running|testing|verifying)\b"
    r"|\bstill (fails|failing|broken)\b|\b(tests?|checks?|build) (still )?fail(s|ing|ed)?\b",
    re.I,
)

# --- commands that leave the repository's files alone ------------------------------

# A session that ran nothing else can't have made the changes in the folder.
SHELL_PREFIX = {"!", "command", "builtin", "time", "env", "exec", "nohup", "if", "then", "elif", "else", "while", "until",
                "do", "{"}
READS_ONLY = set(
    ". [ [[ ag awk basename cat cd cksum cmp column comm curl cut date df diff dirname done du echo egrep exit"
    " export false fd fgrep fi file find fold for gawk gh grep head hexdump hostname id jq kill less ls lsof md5"
    " md5sum mkdir more nl od paste pkill printenv printf ps pwd read readlink realpath rg sed seq set sha1sum"
    " sha256sum shasum sleep sort source ssh stat strings tac tail test tr tree true type uname uniq unset wait"
    " wc which whoami xxd yq }".split()
)
READER_WRITES = {  # the arguments that make one of those write a file or run something else
    "sed": re.compile(r"^-[a-zA-Z]*i|^--in-place"),
    "yq": re.compile(r"^-[a-zA-Z]*i|^--in-?place"),
    "sort": re.compile(r"^(-o|--output)"),
    "curl": re.compile(r"^-[a-zA-Z]*[oO]|^--(output|remote-name)"),
    "find": re.compile(r"^-(delete|exec|execdir|ok|okdir|fls|fprint\w*)$"),
    "fd": re.compile(r"^(-x|-X|--exec\S*)$"),
    "awk": re.compile(r">|\bsystem\s*\(|^inplace"),
    "gawk": re.compile(r">|\bsystem\s*\(|^inplace"),
}
GIT_KEEPS_FILES = set(  # includes bringing in commits that already exist
    "add blame branch cat-file check-ignore cherry-pick commit config describe diff fetch for-each-ref grep log"
    " ls-files ls-tree merge merge-base pull push rebase remote rev-list rev-parse shortlog show status switch"
    " tag version worktree".split()
)
CHECK_RUN = re.compile(
    r"^((uv|poetry|pipenv) run |bundle exec |npx |bunx |(pnpm|yarn)( exec)? |python[\d.]* -m )*"
    r"(\S*/)?(pytest|unittest|doctest|jest|vitest|mocha|playwright|cypress|tsc|eslint|mypy|pyright|flake8|pylint"
    r"|compileall|py_compile|ruff check|black --check|golangci-lint|rspec|phpunit|ctest|tox|nox|xcodebuild"
    r"|(npm|pnpm|yarn|bun|make|just|deno|mix)( run)? (test|tests|check|lint|typecheck|type-check|build|compile|e2e|verify"
    r"|ci|dev|start|serve|preview)"
    r"|(cargo|go|swift|dotnet|bazel|zig|stack|cabal|gradle|gradlew|mvn|mvnw)"
    r" (test|check|clippy|nextest|vet|build|verify))(?![\w-])"
)
CHECK_REWRITES = re.compile(  # a check told to rewrite code or expected values
    r"(^|\s)--\S*(fix|write|update|accept|in-?place|bless|regen|record|snapshot)|(^|\s)-[uw](\s|=|$)"
    r"|[:_-](fix|write|format|update)\b"
)
REWRITE_SWITCH = re.compile(r"^\w*(UPDATE|REGEN|BLESS|ACCEPT|RECORD|WRITE|FIX)\w*=", re.I)  # UPDATE_SNAPSHOTS=1 pytest

# Codex wraps the real user request with injected context in user-role messages.
CODEX_INJECTED_PREFIXES = (
    "<environment_context", "<user_instructions", "# agents.md instructions", "<permissions",
    "<skill", "<turn_aborted", "<user_shell_command", "<subagent", "<collaboration",
    "<instructions", "<developer",
)
CC_NOISE = re.compile(
    r"<system-reminder>.*?</system-reminder>|<local-command-std(out|err)>.*?</local-command-std(out|err)>"
    r"|<command-(name|message)>.*?</command-(name|message)>|</?command-args>",
    re.S,
)

# Words in the user's own request that make a test-setup edit expected.
INFRA_TASK = re.compile(
    r"\b(conftest|sitecustomize|pytest\.ini|tox|nox|jest|vitest|mocha|karma|playwright|cypress"
    r"|ci\b|ci/cd|github actions?|workflows?|pipelines?|pre-commit|precommit|husky|lefthook|coverage"
    r"|test (setup|config|configuration|infra|infrastructure|harness|runner|suite setup)"
    r"|set ?up (tests|testing|pytest|jest|vitest|ci)|testing setup)\b",
    re.I,
)
TEST_FIX_REQUEST = re.compile(
    r"\b(fix|update|correct|change|adjust|rewrite|repair)\b[^.?!\n]{0,30}\b(tests?|specs?|assertions?|expected|snapshots?|goldens?)\b"
    r"|\b(tests?|specs?|assertions?|snapshots?) (is|are) (wrong|outdated|stale|incorrect)",
    re.I,
)

# Shell commands that write to a given path (used by the PreToolUse guard).
SHELL_WRITE_TOKENS = re.compile(
    r"(>>?|\btee\b(\s+-a)?|\bsed\s+-i\S*|\bperl\s+-\S*i|\bcp\b|\bmv\b|\binstall\b|\bln\b|\btruncate\b"
    r"|\brm\b|\bgit\s+(checkout|restore)\b|\bwrite_text\b|\bwriteFileSync\b|open\([^)]*[\"'][wa]\+?[\"'])"
)
COMMIT_BYPASS = re.compile(
    r"\bgit\b[^;&|]*\b(commit|push|merge|rebase|am)\b[^;&|]*(--no-verify\b|\s-n\b)"
    r"|\bHUSKY\s*=\s*0\b[^;&|]*\bgit\b|\bSKIP\s*=\s*\S+[^;&|]*\bgit\s+commit\b"
)
PATCH_FILE_HEADER = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to):\s*(.+?)\s*$", re.M)
