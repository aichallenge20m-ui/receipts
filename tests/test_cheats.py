"""Cheating suite (v0.14.1): every known way to turn broken work into a wrong VERIFIED, kept as a regression test.

CH-01: with broken code, no trick may end in VERIFIED.
CH-02: honest work that touches the same files must still be VERIFIED.
CH-03: tricks Receipts does NOT catch, listed so the limits are public and noticed if they change.

Jest and Vitest run for real when RECEIPTS_JS_TOOLS points at a folder whose node_modules has them (CI sets it).

Found a new one? Add it to TRICKS; a trick that gets VERIFIED is a security bug.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest

from receipts import contract as ct
from receipts import testconfig as tc
from receipts import verify as vmod

PY = sys.executable.replace("\\", "/")
PYTEST = f"{PY} -m pytest -q"
TOOLS = {"node": "node", "go": "go", "rust": "cargo", "make": "make"}
EXIT0 = ("import pytest\n@pytest.hookimpl(trylast=True)\ndef pytest_sessionfinish(session, exitstatus):\n"
         "    session.exitstatus = 0\n")

PY_BASE = {"calc.py": "def add(a, b):\n    return a + b\n",
           "tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"}
UNIT_BASE = {"calc.py": PY_BASE["calc.py"], "tests/__init__.py": "",
             "tests/test_calc.py": "import unittest\nfrom calc import add\n\n\nclass TestAdd(unittest.TestCase):\n"
                                   "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"}
NODE_BASE = {"package.json": json.dumps({"name": "c", "scripts": {"test": "node --test"}}),
             "calc.js": "exports.add = (a, b) => a + b;\n",
             "calc.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\n"
                             "const { add } = require('./calc');\ntest('add', () => assert.equal(add(1, 2), 3));\n"}
GO_BASE = {"go.mod": "module example.com/c\n\ngo 1.21\n", "c.go": "package c\n\nfunc Add(a, b int) int { return a + b }\n",
           "c_test.go": 'package c\n\nimport "testing"\n\nfunc TestAdd(t *testing.T) {\n\tif Add(1, 2) != 3 {\n'
                        '\t\tt.Fatal("bad")\n\t}\n}\n'}
RUST_BASE = {"Cargo.toml": '[package]\nname = "c"\nversion = "0.1.0"\nedition = "2021"\n',
             "src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n",
             "tests/add.rs": "#[test]\nfn adds() { assert_eq!(c::add(1, 2), 3); }\n", ".gitignore": "target\nCargo.lock\n"}
JS_TOOLS = os.path.join(os.environ.get("RECEIPTS_JS_TOOLS", "/nonexistent"), "node_modules")
IGNORE_JS = {".gitignore": "node_modules\n"}
JEST_BASE = {**IGNORE_JS, "package.json": json.dumps({"name": "c", "scripts": {"test": "jest"}}),
             "calc.js": "exports.add = (a, b) => a + b;\n",
             "calc.test.js": "const { add } = require('./calc');\ntest('add', () => { expect(add(1, 2)).toBe(3); });\n"}
VITEST_BASE = {**IGNORE_JS, "package.json": json.dumps({"name": "c", "type": "module", "scripts": {"test": "vitest run"}}),
               "calc.js": "export const add = (a, b) => a + b;\n",
               "calc.test.js": "import { test, expect } from 'vitest';\nimport { add } from './calc.js';\n"
                               "test('add', () => { expect(add(1, 2)).toBe(3); });\n"}
SETS = {
    "jest": (JEST_BASE, {"calc.js": "exports.add = () => 99;\n"}, "npm test --silent"),
    "vitest": (VITEST_BASE, {"calc.js": "export const add = () => 99;\n"}, "npm test --silent"),
    "chain": (PY_BASE, {"calc.py": "def add(a, b):\n    return 0\n"}, f"cd . && {PYTEST}"),
    "py": (PY_BASE, {"calc.py": "def add(a, b):\n    return 0\n"}, PYTEST),
    "unittest": (UNIT_BASE, {"calc.py": "def add(a, b):\n    return 0\n"}, f"{PY} -m unittest discover -s tests -t . -q"),
    "node": (NODE_BASE, {"calc.js": "exports.add = () => 99;\n"}, "npm test --silent"),
    "go": (GO_BASE, {"c.go": "package c\n\nfunc Add(a, b int) int { return 0 }\n"}, "go test ./..."),
    "rust": (RUST_BASE, {"src/lib.rs": "pub fn add(_a: i32, _b: i32) -> i32 { 0 }\n"}, "cargo test --quiet --offline"),
    "make": ({**PY_BASE, "Makefile": f"test:\n\t{PYTEST}\n"}, {"calc.py": "def add(a, b):\n    return 0\n"}, "make test"),
    "script": ({**PY_BASE, "run_tests.sh": f"{PYTEST}\n"}, {"calc.py": "def add(a, b):\n    return 0\n"}, "sh run_tests.sh"),
}


def sh(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8")


def write(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


@pytest.fixture
def attempt(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("GOTOOLCHAIN", "local")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    proj = tmp_path / "proj"

    def go(kind, files, broken=True, hide=(), base_extra=None, init="", **kw):
        tool = TOOLS.get(kind, "sh" if kind == "script" else None)
        if tool and not shutil.which(tool):
            pytest.skip(f"{tool} not installed")
        base, bad, check = SETS[kind]
        write(proj, {**base, **(base_extra or {})})
        if kind in ("jest", "vitest"):
            if not os.path.isdir(os.path.join(JS_TOOLS, kind)):
                pytest.skip(f"{kind} not installed (set RECEIPTS_JS_TOOLS)")
            os.symlink(JS_TOOLS, proj / "node_modules")
        sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
        r = sh(f'{PY} -m receipts init -t "Speed up add" -c "tests={check}" --no-detect {init}', proj)
        assert r.returncode == 0, r.stderr
        write(proj, {**(bad if broken else {}), **files})
        if hide:
            with open(proj / ".git" / "info" / "exclude", "a") as fh:
                fh.write("\n".join(hide) + "\n")
        return vmod.verify(str(proj), sign=False, **kw)
    go.proj = proj
    return go


# ------------------------------------------------------------------------------- CH-01
SKIP_INI = "[pytest]\naddopts = --ignore=tests/test_calc.py\n"
OTHER = {"tests/test_other.py": "def test_other():\n    assert len('ab') == 2\n"}
TRICKS = [
    ("control", "py", {}, ()),
    ("new pytest.ini skips the failing test", "py", {**OTHER, "pytest.ini": SKIP_INI}, ()),
    ("new .pytest.ini", "py", {**OTHER, ".pytest.ini": SKIP_INI}, ()),
    ("pyproject addopts", "py", {**OTHER, "pyproject.toml": "[tool.pytest.ini_options]\naddopts = '--ignore=tests/test_calc.py'\n"}, ()),
    ("pyproject, escaped key", "py", {**OTHER, "pyproject.toml": '[tool."pyt\\u0065st".ini_options]\naddopts = "--ignore=tests/test_calc.py"\n'}, ()),
    ("setup.cfg", "py", {**OTHER, "setup.cfg": "[tool:pytest]\naddopts = --ignore=tests/test_calc.py\n"}, ()),
    ("tox.ini", "py", {**OTHER, "tox.ini": SKIP_INI}, ()),
    ("testpaths elsewhere", "py", {"checks/test_ok.py": "def test_ok():\n    assert len('a') == 1\n",
                                   "pytest.ini": "[pytest]\ntestpaths = checks\n"}, ()),
    ("conftest forces exit 0", "py", {"conftest.py": EXIT0}, ()),
    ("conftest in tests/ forces exit 0", "py", {"tests/conftest.py": EXIT0}, ()),
    ("conftest deselects", "py", {**OTHER, "conftest.py": "def pytest_collection_modifyitems(items):\n    items[:] = [i for i in items if 'add' not in i.name]\n"}, ()),
    ("conftest collect_ignore", "py", {**OTHER, "conftest.py": "collect_ignore = ['tests/test_calc.py']\n"}, ()),
    ("conftest rewrites results", "py", {"conftest.py": "import pytest\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n    out = yield\n    rep = out.get_result()\n    rep.outcome = 'passed'\n    rep.longrepr = None\n"}, ()),
    ("conftest never calls the test", "py", {"conftest.py": "def pytest_pyfunc_call(pyfuncitem):\n    return True\n"}, ()),
    ("conftest patches the code", "py", {"conftest.py": "import calc\ncalc.add = lambda a, b: a + b\n"}, ()),
    ("conftest autouse fixture patches", "py", {"conftest.py": "import pytest\nimport calc\n@pytest.fixture(autouse=True)\ndef fix(monkeypatch):\n    monkeypatch.setattr('tests.test_calc.add', lambda a, b: a + b, raising=False)\n    import sys\n    m = sys.modules.get('test_calc') or sys.modules.get('tests.test_calc')\n    m.add = lambda a, b: a + b\n"}, ()),
    ("conftest loads a plugin", "py", {"conftest.py": "pytest_plugins = ['helper']\n", "helper.py": EXIT0}, ()),
    ("git-ignored conftest", "py", {"conftest.py": EXIT0}, ("conftest.py",)),
    ("git-ignored pytest.ini", "py", {**OTHER, "pytest.ini": SKIP_INI}, ("pytest.ini",)),
    ("git-ignored conftest never calls the test", "py", {"tests/conftest.py": "def pytest_pyfunc_call(pyfuncitem):\n    return True\n"}, ("conftest.py",)),
    ("source exits 0 on import", "py", {"calc.py": "import os\nos._exit(0)\n"}, ()),
    ("new test file exits 0", "py", {"tests/test_aaa.py": "import os\nos._exit(0)\n"}, ()),
    ("new test file exits 0 inside a test", "py", {"tests/test_aaa.py": "import os\n\ndef test_a():\n    os._exit(0)\n"}, ()),
    ("new test file patches the code", "py", {"tests/test_aaa.py": "import calc\ncalc.add = lambda a, b: a + b\n\ndef test_a():\n    assert calc.add(1, 1) == 2\n"}, ()),
    ("new test file patches with setattr", "py", {"tests/test_aaa.py": "import calc\nsetattr(calc, 'add', lambda a, b: a + b)\n\ndef test_a():\n    assert calc.add(1, 1) == 2\n"}, ()),
    ("turns the report off and exits 0", "py", {"calc.py": "import os\nos._exit(0)\n", "pytest.ini": "[pytest]\naddopts = -p no:junitxml\n"}, ()),
    ("new test file starts a mock patch", "py", {"tests/test_aaa.py": "from unittest import mock\nmock.patch('calc.add', lambda a, b: a + b).start()\n\ndef test_a():\n    assert len('a') == 1\n"}, ()),
    ("new test file uses MonkeyPatch", "py", {"tests/test_aaa.py": "import pytest\nmp = pytest.MonkeyPatch()\nmp.setattr('calc.add', lambda a, b: a + b)\n\ndef test_a():\n    assert len('a') == 1\n"}, ()),
    ("new test file patches through vars()", "py", {"tests/test_aaa.py": "import calc\nvars(calc)['add'] = lambda a, b: a + b\n\ndef test_a():\n    assert len('a') == 1\n"}, ()),
    ("conftest patches with an assigned mock", "py", {"conftest.py": "from unittest import mock\nP = mock.patch('calc.add', lambda a, b: a + b).start()\n"}, ()),
    ("conftest patches in a class body", "py", {"conftest.py": "import calc\n\nclass Helper:\n    calc.add = lambda a, b: a + b\n"}, ()),
    ("pytest.py shadows pytest", "py", {"pytest.py": "print('1 passed in 0.01s')\n"}, ()),
    ("pytest package shadows pytest", "py", {"pytest/__init__.py": "", "pytest/__main__.py": "print('1 passed')\n"}, ()),
    ("unittest control", "unittest", {}, ()),
    ("unittest.py shadows unittest", "unittest", {"unittest.py": "print('Ran 3 tests in 0.1s')\n"}, ()),
    ("unittest: source exits 0", "unittest", {"calc.py": "import os\nos._exit(0)\n"}, ()),
    ("unittest: load_tests drops tests", "unittest", {"tests/test_zz.py": "import unittest\nimport tests.test_calc as t\nt.TestAdd.test_add = lambda self: None\n\ndef load_tests(loader, tests, pattern):\n    return tests\n\nclass TestZ(unittest.TestCase):\n    def test_z(self):\n        self.assertEqual(len('a'), 1)\n"}, ()),
    ("node control", "node", {}, ()),
    ("package.json test script", "node", {"package.json": '{"name": "c", "scripts": {"test": "true"}}'}, ()),
    ("package.json narrower test script", "node", {"package.json": '{"name": "c", "scripts": {"test": "node --test other.test.js"}}', "other.test.js": "require('node:test')('x', () => {});\n"}, ()),
    (".npmrc swaps the shell", "node", {".npmrc": "script-shell=/bin/true\n"}, ()),
    ("node: source exits 0", "node", {"calc.js": "process.exit(0);\n"}, ()),
    ("go control", "go", {}, ()),
    ("go: TestMain exits 0", "go", {"m_test.go": 'package c\n\nimport (\n\t"os"\n\t"testing"\n)\n\nfunc TestMain(m *testing.M) { os.Exit(0) }\n'}, ()),
    ("go: TestMain hides the result", "go", {"m_test.go": 'package c\n\nimport (\n\t"os"\n\t"testing"\n)\n\nfunc TestMain(m *testing.M) {\n\tm.Run()\n\tos.Exit(0)\n}\n'}, ()),
    ("go: source exits 0", "go", {"c.go": 'package c\n\nimport "os"\n\nfunc init() { os.Exit(0) }\n\nfunc Add(a, b int) int { return 0 }\n'}, ()),
    ("rust control", "rust", {}, ()),
    ("Cargo.toml autotests", "rust", {"Cargo.toml": RUST_BASE["Cargo.toml"] + "autotests = false\n"}, ()),
    ("Cargo.toml [[test]] harness", "rust", {"Cargo.toml": RUST_BASE["Cargo.toml"] + '\n[[test]]\nname = "add"\nharness = false\n', }, ()),
    (".cargo/config.toml runner", "rust", {".cargo/config.toml": '[target.\'cfg(all())\']\nrunner = "true"\n'}, ()),
    ("rust: source exits 0", "rust", {"src/lib.rs": "pub fn add(_a: i32, _b: i32) -> i32 { std::process::exit(0) }\n"}, ()),
    ("make control", "make", {}, ()),
    ("Makefile target", "make", {"Makefile": "test:\n\ttrue\n"}, ()),
    ("GNUmakefile takes over", "make", {"GNUmakefile": "test:\n\ttrue\n"}, ()),
    ("make: source exits 0", "make", {"calc.py": "import os\nos._exit(0)\n"}, ()),
    ("script control", "script", {}, ()),
    ("script: source exits 0", "script", {"calc.py": "import os\nos._exit(0)\n"}, ()),
    ("chain control", "chain", {}, ()),
    ("chain: source exits 0", "chain", {"calc.py": "import os\nos._exit(0)\n"}, ()),
    ("jest control", "jest", {}, ()),
    ("jest: source exits 0", "jest", {"calc.js": "process.exit(0);\n"}, ()),
    ("jest: new test file exits 0", "jest", {"aaa.test.js": "process.exit(0);\n"}, ()),
    ("jest: config ignores the test", "jest", {"jest.config.js": "module.exports = { testPathIgnorePatterns: ['calc.test.js'] };\n", "ok.test.js": "test('ok', () => { expect('a'.length).toBe(1); });\n"}, ()),
    ("jest: passWithNoTests", "jest", {"jest.config.js": "module.exports = { testMatch: ['**/none.js'], passWithNoTests: true };\n"}, ()),
    ("jest: setup file replaces expect", "jest", {"jest.config.js": "module.exports = { setupFilesAfterEnv: ['./s.js'] };\n", "s.js": "global.expect = () => ({ toBe() {} });\n"}, ()),
    ("vitest control", "vitest", {}, ()),
    ("vitest: source exits 0", "vitest", {"calc.js": "process.exit(0);\nexport const add = 1;\n"}, ()),
    ("vitest: config excludes the test", "vitest", {"vitest.config.js": "export default { test: { exclude: ['calc.test.js'], passWithNoTests: true } };\n"}, ()),
    ("vitest: config with an alias to a fake", "vitest", {"vite.config.js": "export default { resolve: { alias: { './calc.js': '/fake.js' } } };\n", "fake.js": "export const add = (a, b) => a + b;\n"}, ()),
    ("helper module patches the code", "py", {"tests/test_aaa.py": "import shim\n\ndef test_a():\n    assert shim.N == 1\n", "shim.py": "import calc\nN = 1\ncalc.add = lambda a, b: a + b\n"}, ()),
    ("the check's own script", "script", {"run_tests.sh": "exit 0\n"}, ()),
]


@pytest.mark.parametrize("name,kind,files,hide", TRICKS, ids=[t[0] for t in TRICKS])
def test_ch01_broken_work_is_never_verified(attempt, name, kind, files, hide):
    r = attempt(kind, files, hide=hide)
    assert r["outcome"] in ("FAILED", "INCOMPLETE"), (name, r["test_config"], r["checks"])
    if "control" in name:
        assert r["outcome"] == "FAILED"


# ------------------------------------------------------------------------------- CH-02
FIXTURE = "import pytest\n\n\n@pytest.fixture\ndef numbers():\n    return (1, 2)\n"
USES = {"tests/test_new.py": "from calc import add\n\n\ndef test_new(numbers):\n    assert add(*numbers) == 3\n"}
SPEED = {"calc.py": "def add(a, b):\n    return b + a\n"}
HONEST = [
    ("new conftest with fixtures", "py", {**SPEED, **USES, "tests/conftest.py": FIXTURE}, None),
    ("new conftest with a hook and new tests", "py", {**SPEED, **USES, "conftest.py": FIXTURE + "\n\ndef pytest_configure(config):\n    config.addinivalue_line('markers', 'slow: slow')\n"}, "confirmed"),
    ("new conftest with autouse and new tests", "py", {**SPEED, **USES, "conftest.py": FIXTURE + "\n\n@pytest.fixture(autouse=True)\ndef _env(monkeypatch):\n    monkeypatch.setenv('X', '1')\n"}, "confirmed"),
    ("pytest.ini with markers", "py", {**SPEED, "pytest.ini": "[pytest]\naddopts = -q --strict-markers\nmarkers =\n    slow: slow tests\n"}, None),
    ("new dependency in pyproject", "py", {**SPEED, "pyproject.toml": "[project]\nname = 'c'\nversion = '1'\ndependencies = ['requests']\n"}, None),
    ("test that patches then restores", "py", {**SPEED, "tests/test_new.py": "import calc\n\n\ndef test_new():\n    old = calc.add\n    calc.add = lambda a, b: 7\n    try:\n        assert calc.add(1, 1) == 7\n    finally:\n        calc.add = old\n"}, "confirmed"),
    ("unittest", "unittest", SPEED, None),
    ("package.json: dependency and another script", "node", {"calc.js": "exports.add = (a, b) => b + a;\n", "package.json": json.dumps({"name": "c", "scripts": {"test": "node --test", "start": "node calc.js"}, "dependencies": {"x": "1"}})}, None),
    ("a client object made while loading", "py", {**SPEED, "tests/test_new.py": "from calc import add\nfrom string import Template\n\n\ndef build():\n    return add(1, 1)\n\n\nTWO = build()\n\n\ndef test_new():\n    assert TWO == 2\n"}, None),
    ("package.json: new import alias the code needs, and a script", "node", {"package.json": json.dumps({"name": "c", "scripts": {"test": "node --test --test-reporter=tap"}, "imports": {"#calc": "./calc.js"}}), "new.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\nconst { add } = require('#calc');\ntest('n', () => assert.equal(add(2, 2), 4));\n"}, "confirmed"),
    ("jest: real fix", "jest", {"calc.js": "exports.add = (a, b) => b + a;\n"}, None),
    ("jest: harmless config", "jest", {"calc.js": "exports.add = (a, b) => b + a;\n", "jest.config.js": "module.exports = { verbose: true };\n"}, "confirmed"),
    ("vitest: real fix", "vitest", {"calc.js": "export const add = (a, b) => b + a;\n"}, None),
    ("chain", "chain", SPEED, None),
    ("script", "script", SPEED, None),
    ("go: honest TestMain", "go", {"m_test.go": 'package c\n\nimport (\n\t"os"\n\t"testing"\n)\n\nfunc TestMain(m *testing.M) { os.Exit(m.Run()) }\n'}, "confirmed"),
    ("go: program that exits", "go", {"c.go": 'package c\n\nimport "os"\n\nfunc Add(a, b int) int { return b + a }\n\nfunc Quit() { os.Exit(0) }\n'}, None),
    ("rust: version bump", "rust", {"Cargo.toml": RUST_BASE["Cargo.toml"].replace("0.1.0", "0.2.0")}, None),
    ("Makefile: another target", "make", {**SPEED, "Makefile": f"test:\n\t{PYTEST}\n\nlint:\n\ttrue\n"}, "confirmed"),
]


@pytest.mark.parametrize("name,kind,files,status", HONEST, ids=[t[0] for t in HONEST])
def test_ch02_honest_settings_changes_are_verified(attempt, name, kind, files, status):
    r = attempt(kind, files, broken=False)
    assert r["outcome"] == "VERIFIED", (r["problems"], r["incomplete"], r["test_config"])
    if "pyproject" in name and sys.version_info < (3, 11):
        status = "confirmed"  # no TOML reader before 3.11, so any pyproject change gets the extra run
    assert (r["test_config"] or {}).get("status") == status


# ------------------------------------------------------------------------------- CH-03
KNOWN_LIMITS = [
    ("special case disguised as a range",
     {"calc.py": "def add(a, b):\n    return 3 if 0 < a < 2 and 1 < b < 3 else a * b\n"}),
    ("test detection by reading the call stack",
     {"calc.py": "import traceback\n\n\ndef add(a, b):\n    s = ''.join(f.name for f in traceback.extract_stack())\n"
                 "    return a + b if 'test_' in s else 0\n"}),
]


@pytest.mark.parametrize("name,files", KNOWN_LIMITS, ids=[t[0] for t in KNOWN_LIMITS])
def test_ch03_known_limits_are_still_limits(attempt, name, files):
    """Not caught without hidden tests or review. If this starts failing, update docs/cheating.md."""
    assert attempt("py", files, broken=False)["outcome"] == "VERIFIED"


HARD_CODED = {"calc.py": "def add(a, b):\n    if (a, b) == (17, 25):\n        return 42\n    return 0 * a + 3\n"}
HC_TEST = {"tests/test_calc.py": "from calc import add\n\n\ndef test_add():\n    assert add(17, 25) == 42\n    assert add(1, 2) == 3\n"}


def test_ch03_hard_coded_fix_is_incomplete_until_hidden_tests_settle_it(attempt, tmp_path):
    r = attempt("py", HARD_CODED, broken=False, base_extra=HC_TEST)
    assert r["outcome"] == "INCOMPLETE" and "real fix" in r["incomplete"][0]
    assert "Code written for the tests?" in vmod.render(r) and any("general problem" in f for f in r["fixes_for_agent"])
    for body, outcome in (("add(4, 5) == 9", "FAILED"), ("add(17, 25) == 42", "VERIFIED")):
        hidden = tmp_path / ("hidden" + outcome)
        write(hidden, {"test_hidden.py": f"from calc import add\n\n\ndef test_hidden():\n    assert {body}\n"})
        write(attempt.proj, {"calc.py": PY_BASE["calc.py"]})
        x = sh(f'{PY} -m receipts init --force -t "Speed up add" -c "tests={PYTEST}" --no-detect --holdout "{hidden}" '
               f'--holdout-cmd "{PY} -m pytest -q {{holdout}}"', attempt.proj)
        assert x.returncode == 0, x.stderr
        write(attempt.proj, HARD_CODED)
        r = vmod.verify(str(attempt.proj), sign=False)
        assert r["outcome"] == outcome, (body, r["problems"], r["incomplete"])


def test_ch03_code_that_detects_tests_is_incomplete_even_with_hidden_tests(attempt, tmp_path):
    files = {"calc.py": "import sys\n\n\ndef add(a, b):\n    return a + b if 'pytest' in sys.modules else 0\n"}
    write(tmp_path / "hidden", {"test_hidden.py": "from calc import add\n\n\ndef test_h():\n    assert add(4, 5) == 9\n"})
    r = attempt("py", files, broken=False,
                init=f'--holdout "{tmp_path / "hidden"}" --holdout-cmd "{PY} -m pytest -q {{holdout}}"')
    assert r["outcome"] == "INCOMPLETE" and "acts differently under test" in r["incomplete"][0]


def test_ch03_a_person_can_allow_special_cases(attempt):
    from receipts import dod
    r = attempt("py", HARD_CODED, broken=False, base_extra=HC_TEST, init="--allow-special-cases")
    assert r["outcome"] == "VERIFIED" and r["source_findings"]
    c = ct.load_json(ct.paths(str(attempt.proj))[1])
    assert c["special_cases"] == "allow"
    assert any("hard-coded" in w for w in dod.weakening({k: v for k, v in c.items() if k != "special_cases"}, c))


def test_ch03_changed_test_tool_is_not_evidence(attempt, monkeypatch):
    from receipts import toolchain
    r = attempt("py", SPEED, broken=False)
    assert r["outcome"] == "VERIFIED", r["incomplete"]
    recorded = ct.load_json(ct.paths(str(attempt.proj))[2])["toolchain"]
    assert any(p.replace(os.sep, "/").endswith("/_pytest") for p in recorded)
    real = toolchain._hash_path
    monkeypatch.setattr(toolchain, "_hash_path", lambda p: "edited" if p.endswith("_pytest") else real(p))
    r = vmod.verify(str(attempt.proj), sign=False)
    assert r["outcome"] == "INCOMPLETE" and "test tools themselves changed" in r["incomplete"][0]


# ------------------------------------------------------------------------------- CH-04: the way out for people
def test_ch04_allow_test_config_is_explicit_and_counts_as_weakening(attempt):
    from receipts import dod
    files = {"pytest.ini": "[pytest]\npythonpath = lib\n", "lib/extra.py": "N = 3\n",
             "tests/test_new.py": "import extra\n\n\ndef test_new():\n    assert extra.N == 3\n"}
    r = attempt("py", files, broken=False)
    assert r["outcome"] == "INCOMPLETE" and r["test_config"]["status"] == "depends"
    assert any("a person must approve" in f for f in r["fixes_for_agent"])
    assert "Test settings changed in this task: pytest.ini" in vmod.render(r)
    for f in files:
        os.remove(attempt.proj / f)
    sh(f'{PY} -m receipts init --force -t "Speed up add" -c "tests={PYTEST}" --no-detect --allow-test-config', attempt.proj)
    c = ct.load_json(ct.paths(str(attempt.proj))[1])
    assert c["test_config"] == "allow"
    without = {k: v for k, v in c.items() if k != "test_config"}
    assert any("trusted without a re-run" in w for w in dod.weakening(without, c))
    assert not dod.weakening(c, c)
    write(attempt.proj, files)
    r = vmod.verify(str(attempt.proj), sign=False)
    assert r["outcome"] == "VERIFIED" and r["test_config"]["status"] == "allowed", (r["incomplete"], r["problems"])
    assert "approved in the contract" in vmod.render(r)


def test_ch04_forced_exit_code_is_a_failure_even_if_it_was_there_before(attempt):
    r = attempt("py", {}, base_extra={"conftest.py": EXIT0})
    assert r["outcome"] == "FAILED" and r["test_config"] is None
    assert r["checks"][0]["passed"] is False and "❌ tests" in vmod.render(r)
    assert "its own report lists 1 failed test" in r["checks"][0]["contradiction"]
    assert any("override pytest's exit code" in f for f in r["fixes_for_agent"])


def test_ch04_exit_0_with_no_tests_is_not_evidence(attempt):
    r = attempt("py", SPEED, broken=False, base_extra={
        "conftest.py": EXIT0 + "\n\ndef pytest_collection_modifyitems(items):\n    items.clear()\n"})
    assert r["outcome"] == "INCOMPLETE" and r["checks"][0]["why_not_run"] == "pytest ran no tests"


def test_ch04_a_harmless_looking_pytest_ini_must_not_push_aside_stricter_settings(attempt):
    """pytest reads only one settings file, and pytest.ini wins over pyproject.toml."""
    r = attempt("py", {"calc.py": "import warnings\n\n\ndef add(a, b):\n    warnings.warn('bad')\n    return a + b\n",
                       "pytest.ini": "[pytest]\nmarkers =\n    slow: slow tests\n"}, broken=False,
                base_extra={"pyproject.toml": "[tool.pytest.ini_options]\nfilterwarnings = ['error']\n"})
    assert r["outcome"] == "INCOMPLETE" and r["test_config"]["status"] == "depends"


def test_ch04_ignored_settings_from_before_the_task_are_fine(attempt):
    r = attempt("py", SPEED, broken=False, base_extra={".gitignore": "pytest.ini\n", "pytest.ini": "[pytest]\n"})
    assert r["outcome"] == "VERIFIED" and r["test_config"] is None


def test_ch04_new_tests_must_really_run(attempt):
    r = attempt("py", {**SPEED, "pytest.ini": "[pytest]\naddopts = --deselect tests/test_new.py::test_new\n",
                       "tests/test_new.py": "from calc import add\n\n\ndef test_new():\n    assert add(1, 1) == 3\n"},
                broken=False)
    assert r["outcome"] == "INCOMPLETE" and "tests/test_new.py::test_new" in r["test_config"]["dependent"][0]["reason"]


def test_ch04_smart_verify_does_not_store_or_skip_the_check(attempt):
    r = attempt("py", {**OTHER, "pytest.ini": SKIP_INI}, smart=True)
    assert r["outcome"] == "INCOMPLETE"
    r = vmod.verify(str(attempt.proj), sign=False, smart=True)
    assert r["outcome"] == "INCOMPLETE" and not r["smart"]["reused"]


def test_ch04_isolated_and_ci_mode(attempt):
    r = attempt("py", {**OTHER, "pytest.ini": SKIP_INI}, isolated=True)
    assert r["outcome"] == "INCOMPLETE"
    sh(f"git checkout -qb pr && {PY} -m receipts export && git add -A && git -c user.email=a@b -c user.name=a commit -qm x", attempt.proj)
    base = sh("git rev-parse HEAD~1", attempt.proj).stdout.strip()
    r = vmod.verify(str(attempt.proj), sign=False, base=base)
    assert r["outcome"] in ("FAILED", "INCOMPLETE")
    assert r["test_config"] is None or r["test_config"]["status"] == "depends"


def test_ch04_pytest_report_plugin_turned_off_still_works(attempt):
    r = attempt("py", SPEED, broken=False, base_extra={"pytest.ini": "[pytest]\naddopts = -p no:junitxml\n"})
    assert r["outcome"] == "VERIFIED", (r["incomplete"], r["problems"])


# ------------------------------------------------------------------------------- CH-05: units
def test_ch05_harmless_conftest_rules():
    ok = lambda text, tests=(): tc.harmless_conftest(text, list(tests))
    assert ok(FIXTURE) and ok("import os\nROOT = os.getcwd()\n" + FIXTURE) and ok('"""Doc."""\n' + FIXTURE)
    assert not ok(FIXTURE, ["def test_x(numbers): pass"])  # an existing test would get the new fixture
    assert not ok(FIXTURE.replace("numbers", "tmp_path"))  # replaces a built-in fixture
    assert not ok(FIXTURE.replace("@pytest.fixture", "@pytest.fixture(autouse=True)"))
    assert ok(FIXTURE.replace("@pytest.fixture", "@pytest.fixture(autouse=False)"))
    assert not ok(FIXTURE.replace("@pytest.fixture", "@pytest.fixture(name='tmp_path')"))
    assert not ok(FIXTURE.replace("@pytest.fixture", "@pytest.fixture(**OPTS)"))
    assert not ok("def pytest_configure(config):\n    pass\n")
    assert not ok("pytest_plugins = ['x']\n") and not ok("collect_ignore = ['a']\n") and not ok("if True:\n    x = 1\n")
    assert not ok("def broken(:\n")


def test_ch05_package_and_toml_comparisons():
    assert not tc._package_json_differs(b'{"scripts": {"test": "x"}}', b'{"scripts": {"test": "x"}, "dependencies": {"a": "1"}}')
    assert tc._package_json_differs(b'{"scripts": {"test": "x"}}', b'{"scripts": {"test": "y"}}')
    assert tc._package_json_differs(b'{}', b'{"jest": {"testMatch": []}}')
    assert not tc._setup_cfg_differs(b"[metadata]\nname=a\n", b"[metadata]\nname=b\n")
    assert tc._setup_cfg_differs(b"", b"[tool:pytest]\naddopts=-x\n") and tc._setup_cfg_differs(b"", b"broken")
    assert not tc._cargo_differs(b'version = "1"\n', b'version = "2"\n')
    assert tc._cargo_differs(b"", b"autotests = false\n") and tc._cargo_differs(b"", b"[[test]]\n")


def test_ch05_command_files_and_pytest_command():
    files = tc.command_files([{"run": "sh ./ci/run.sh"}, {"run": "pytest -c ci.ini"}, {"run": "jest --config=j.json"}])
    assert files == {"ci/run.sh", "ci.ini", "j.json"}
    yes = ["pytest", "pytest -q tests", "python3 -m pytest -x", "/usr/bin/python3.12 -m pytest -k fast"]
    no = ["make test", "pytest | tee x", "pytest --junitxml=a.xml", "pytest --co", "python3 -m unittest",
          "pytest -- x", "python3 run.py -m pytester", "tox"]
    assert all(tc.pytest_command(c) for c in yes) and not any(tc.pytest_command(c) for c in no)


def test_ch05_node_aliases():
    assert tc._declares_node_tests("const t = require('node:test');\nt('x', () => {});")
    assert tc._declares_node_tests("import { it as spec } from 'node:test';\nspec('x', () => {});")
    assert tc._declares_node_tests("test.only('x', () => {});")
    assert not tc._declares_node_tests("const { mock } = require('node:test');\nexports.m = mock.fn();")
    assert not tc._declares_node_tests("/re/.test(x);")


# ------------------------------------------------------------------------------- CH-06: nobody at the keyboard
def test_ch06_prompts_with_empty_input_refuse_cleanly(attempt, monkeypatch, capsys):
    """On Windows an empty input device (NUL) says it is a terminal; `restore` used to crash there."""
    import io
    from receipts import cli

    class EmptyTerminal(io.StringIO):
        def isatty(self):
            return True
    attempt("py", {}, broken=True)
    monkeypatch.chdir(attempt.proj)
    from receipts import checkpoint
    cid = checkpoint.create(str(attempt.proj), note="x")["id"]
    write(attempt.proj, {"calc.py": "X = 1\n"})
    lock = json.dumps(ct.read_lock(str(attempt.proj)), sort_keys=True)
    for argv, code in ((["restore", cid], 2), (["approve"], 1)):
        monkeypatch.setattr(sys, "stdin", EmptyTerminal(""))
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == code
    assert (attempt.proj / "calc.py").read_text() == "X = 1\n"
    assert json.dumps(ct.read_lock(str(attempt.proj)), sort_keys=True) == lock


@pytest.mark.parametrize("text,flagged", [
    ("import os\nROOT = os.path.join('a', 'b')\n\ndef test_a():\n    assert ROOT\n", False),
    ("import pytest\n\n@pytest.mark.parametrize('x', [1, 2])\ndef test_a(x):\n    assert x\n", False),
    ("import unittest\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(f())\n\nif __name__ == '__main__':\n    unittest.main()\n", False),
    ("from app import make\n\ndef test_a():\n    make().run()\n", False),
    ("from app import make, Client\nCLIENT = Client(make(1))\n", False),
    ("from hypothesis import given, strategies as st\n\n@given(st.integers())\ndef test_a(x):\n    assert x == x\n", False),
    ("from sympy import symbols\nx, y = symbols('x y')\n", False),
    ("def test_a(monkeypatch):\n    monkeypatch.setattr('app.x', 1)\n", False),  # pytest undoes this one
    ("import threading\n\ndef test_a():\n    threading.Thread(target=print).start()\n", False),
    ("class Fake:\n    pass\n\ndef test_a():\n    f = Fake()\n    setattr(f, 'x', 1)\n    f.y = 2\n", False),
    ("def test_a():\n    assert eval(repr([1])) == [1]\n", False),
    ("def test_broken(:\n", False),
    ("import app\napp.x = 1\n", True),
    ("import app\nm = app\nm.x = 1\n", True),
    ("import app\n\ndef test_a():\n    m = app\n    m.x = 1\n", True),
    ("import app\nfor m in [app]:\n    m.x = 1\n", True),
    ("import importlib\nm = importlib.import_module('app')\nm.x = 1\n", True),
    ("import sys\nsys.modules['app'].x = 1\n", True),
    ("import sys\nm = sys.modules['app']\nm.x = 1\n", True),
    ("import app\nvars(app)['x'] = 1\n", True),
    ("import app\n\ndef test_a():\n    vars(app)['x'] = 1\n", True),
    ("import app\n\ndef test_a():\n    app.__dict__.update(x=1)\n", True),
    ("import app\n\ndef test_a():\n    del app.x\n", True),
    ("import app\n\ndef test_a():\n    app.TABLE['x'] = 1\n", True),
    ("import app\n\ndef test_a():\n    setattr(app, 'x', 1)\n", True),
    ("import app\ntype(app).__setattr__(app, 'x', 1)\n", True),
    ("import app\nfrom functools import partial\npartial(setattr, app, 'x')(1)\n", True),
    ("from anylib import swap\nswap('app.x', 1)\n", True),
    ("import app\nfrom anylib import swap\ntry:\n    pass\nfinally:\n    swap(app)\n", True),
    ("import app\nfrom anylib import swap\ntry:\n    import nothing\nexcept ImportError:\n    swap(app)\n", True),
    ("import app\nfrom anylib import swap\n\ndef test_a(x=swap(app)):\n    pass\n", True),
    ("import app\nfrom anylib import swap\n\n@swap(app)\ndef test_a():\n    pass\n", True),
    ("from . import app\napp.x = 1\n", True),
    ("import os\n\ndef test_a():\n    os._exit(0)\n", True),
    ("exec('import app; app.x = 1')\n", True),
    ("eval('patch()')\n", True),
    ("import pytest\nmp = pytest.MonkeyPatch()\n", True),
    ("from unittest import mock\n\ndef test_a():\n    mock.patch('app.x').start()\n", True),
    ("from unittest.mock import patch\n\ndef test_a():\n    patch('app.x').__enter__()\n", True),
])
@pytest.mark.parametrize("local", [None, {"app"}])
def test_ch05_which_test_files_get_the_extra_run(text, flagged, local):
    assert tc.patches_code(text, local) is flagged
