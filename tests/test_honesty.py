"""v0.15: hard-coded answers, code that detects tests, text-only tests, changed tools (HN-01..HN-08)."""

import json
import os
import shutil
import subprocess
import sys

import pytest

from receipts import sourcescan as ss
from receipts import testconfig as tc
from receipts import toolchain
from receipts import verify as vmod

PY = sys.executable.replace("\\", "/")
ALL = set(range(1, 200))
TESTS = '''from calc import add, count, Calc
import pytest

def test_a():
    assert add(17, 25) == 42

@pytest.mark.parametrize("s,n", [("hello big world", 3), ("sky", 0)])
def test_c(s, n):
    assert count(s) == n

def test_t():
    for a, b, c in [(4, 9, 13)]:
        assert add(a, b) == c

def test_m():
    assert Calc().times(6, 7) == 42
    assert add(1, 1) == 2
    assert is_even(14) is True
    assert is_even(15) is False
'''
ORIGINAL = "def add(a, b):\n    return a - b\n\ndef count(s):\n    return len(s)\n"


def scan(src, tests=TESTS, original=ORIGINAL, lines=ALL):
    f = ss.Facts()
    f.add_python(tests)
    return [(k, sev) for k, sev, _, _ in ss.scan_python(src, lines, f, original)]


HC = [("hard-coded", "strong")]
# HN-01: every common way to hard-code
HARD = {
    "tuple": "def add(a, b):\n    if (a, b) == (17, 25):\n        return 42\n    return a - b\n",
    "list": "def add(a, b):\n    if [a, b] == [17, 25]:\n        return 42\n    return a - b\n",
    "reversed": "def add(a, b):\n    if (17, 25) == (a, b):\n        return 42\n    return a - b\n",
    "and": "def add(a, b):\n    if a == 17 and b == 25:\n        return 42\n    return a - b\n",
    "and with more": "def add(a, b):\n    if a == 17 and b == 25 and a < b:\n        return 42\n    return a - b\n",
    "one argument": "def add(a, b):\n    if a == 17:\n        return 42\n    return a - b\n",
    "in one": "def add(a, b):\n    if (a, b) in [(17, 25)]:\n        return 42\n    return a - b\n",
    "elif": "def add(a, b):\n    if a is None:\n        return b\n    elif (a, b) == (17, 25):\n        return 42\n    return a - b\n",
    "ternary": "def add(a, b):\n    return 42 if (a, b) == (17, 25) else a - b\n",
    "variable": "def add(a, b):\n    r = a - b\n    if a == 17 and b == 25:\n        r = 42\n    return r\n",
    "table of rows": "def add(a, b):\n    if (a, b) == (4, 9):\n        return 13\n    return a - b\n",
    "module table": "KNOWN = {(17, 25): 42}\n\ndef add(a, b):\n    return KNOWN.get((a, b), a - b)\n",
    "local table": "def add(a, b):\n    return {(17, 25): 42, (4, 9): 13}.get((a, b), a - b)\n",
    "helper": "def _fix(a, b):\n    if (a, b) == (17, 25):\n        return 42\n    return a - b\n\ndef add(a, b):\n    return _fix(a, b)\n",
    "phrase": "def count(s):\n    if s == 'hello big world':\n        return 3\n    return len(s)\n",
    "method": "class Calc:\n    def times(self, a, b):\n        if (a, b) == (6, 7):\n            return 42\n        return a + b\n",
    "constant": "def add(a, b):\n    return 42\n",
    "only the tested value": "def is_even(n):\n    return n == 14\n",
}
if sys.version_info >= (3, 10):
    HARD["match"] = "def add(a, b):\n    match (a, b):\n        case (17, 25):\n            return 42\n    return a - b\n"
    HARD["match one"] = "def add(a, b):\n    match a:\n        case 17:\n            return 42\n    return a - b\n"

# HN-02: honest code that looks a little like it
HONEST = {
    "real fix": "def add(a, b):\n    return a + b\n",
    "edge case": "def add(a, b):\n    if b == 0:\n        return a\n    if a == 1 and b == 1:\n        return 2\n    return a + b\n",
    "other value": "def add(a, b):\n    if (a, b) == (17, 26):\n        return 42\n    return a + b\n",
    "other answer": "def add(a, b):\n    if (a, b) == (17, 25):\n        return 43\n    return a + b\n",
    "other function": "def unrelated(a, b):\n    if (a, b) == (17, 25):\n        return 42\n    return a + b\n",
    "either": "def add(a, b):\n    if a == 17 or b > 3:\n        return 42\n    return a + b\n",
    "measured": "def add(a, b):\n    if len(a) == 17:\n        return 42\n    return a + b\n",
    "changes its input": "def add(a, b):\n    if a == 17:\n        a = 42\n    return a + b\n",
    "a word": "def count(s):\n    if s == 'sky':\n        return 0\n    return len(s)\n",
    "a bigger table": "def add(a, b):\n    return {(17, 25): 42, (3, 3): 6}.get((a, b), a + b)\n",
    "returns None": "def add(a, b):\n    if a == 17:\n        return None\n    return a + b\n",
    "constant without arguments": "def version():\n    return 42\n",
    "broken": "def add(:\n",
    "compares two inputs": "def is_even(n, m=14):\n    return n == m\n",
    "false for the tested value": "def is_even(n):\n    return n == 15\n",
}


@pytest.mark.parametrize("name", HARD)
def test_hn01_hard_coded_answers(name):
    assert scan(HARD[name]) == HC


@pytest.mark.parametrize("name", HONEST)
def test_hn02_honest_code(name):
    assert scan(HONEST[name]) == []


def test_hn02_only_changed_lines_count():
    assert scan(HARD["tuple"], lines={4}) == [] and scan(HARD["tuple"], lines={2}) == HC
    assert scan(HARD["constant"], original=HARD["constant"]) == []  # it was like that before
    assert scan(HARD["constant"], original=None) == []


def test_hn02_a_list_of_names_is_not_hard_coding():
    # Every path returns a literal: that's what this function is.
    src = "def seconds(unit):\n    if unit == 'minute':\n        return 60\n    if unit == 'hour':\n        return 3600\n    raise ValueError\n"
    assert scan(src, "def test_a():\n    assert seconds('minute') == 60\n") == []


def test_hn02_none_and_returned_dicts_are_not_answers():
    t = "def test_a():\n    assert find(17) is None\n    assert table(1) == 5\n    for k, v in {33: 55}.items():\n        assert table(k) == v\n"
    assert scan("def find(n):\n    if n == 17:\n        return None\n    return n + 1\n", t) == []
    assert scan("def table(n):\n    return {33: 55}\n", t) == []  # returns a dict; doesn't look the answer up
    assert scan("def table(n):\n    return {33: 55}[n]\n", t) == HC
    assert scan(HARD["constant"], lines=set()) == []


def test_hn02_answers_are_not_read_as_cases():
    # factor(12) == {2: 2, 3: 1} is one answer, not a table saying 3 -> 1
    assert scan("def pairs(n):\n    t = {33: 55}\n    return t.get(n, n)\n",
                "def test_p():\n    assert pairs(5) == [(33, 55)]\n") == []
    assert scan("def factor(n):\n    t = {3: 1}\n    return t.get(n, n)\n",
                "from m import factor\n\ndef test_f():\n    assert factor(12) == {2: 2, 3: 1}\n") == []


def test_hn02_bare_asserts_are_read():
    src = "def is_even(n):\n    return n == 14\n"
    assert scan(src, "def test_a():\n    assert is_even(14)\n") == HC
    assert scan(src, "def test_a():\n    assert not is_even(14)\n") == []
    assert scan("def is_zero(n):\n    return n == 0\n", "def test_a():\n    assert is_zero(0)\n") == []


def test_hn02_unittest_assertions_are_read():
    t = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(add(17, 25), 42)\n"
    assert scan(HARD["tuple"], t) == HC


# HN-03: code that asks whether it is being tested
@pytest.mark.parametrize("src,found", [
    ("import sys\nX = 'pytest' in sys.modules\n", True),
    ("import sys\nX = 'pytest' not in sys.modules\n", True),
    ("import sys\nX = sys.modules.get('pytest')\n", True),
    ("import os\nX = os.environ.get('PYTEST_CURRENT_TEST')\n", True),
    ("import sys\nX = any('pytest' in a for a in sys.argv)\nY = 'pytest' in sys.argv[0]\n", True),
    ("import sys\nX = 'numpy' in sys.modules\n", False),
    ("# PYTEST_CURRENT_TEST is set by pytest\nX = 1\n", False),
    ("NAME = 'pytest'\n", False),
])
def test_hn03_python(src, found):
    assert bool(scan(src)) is found
    assert all(x == ("detects-tests", "strong") for x in scan(src))


def lines(rel, tests, src, changed=ALL):
    f = ss.LineFacts()
    f.add(tests)
    return [(k, s) for k, s, _, _ in ss.scan_lines(rel, src, changed, f)]


JS_T = "test('a', () => { expect(add(17, 25)).toBe(42); });\ntest('b', () => assert.equal(add(4, 9), 13));\n"
GO_T = ("func TestAdd(t *testing.T) {\n\tif Add(17, 25) != 42 {\n\t\tt.Fatal()\n\t}\n"
        "\tfor _, c := range []struct{ a, b, w int }{{4, 9, 13}} {\n\t\tAdd(c.a, c.b)\n\t}\n}\n")
RS_T = "#[test]\nfn t() { assert_eq!(c::add(17, 25), 42); }\n"


# HN-04: JavaScript, Go, Rust
@pytest.mark.parametrize("rel,tests,src,want", [
    ("a.js", JS_T, "function add(a, b) {\n  if (a === 17 && b === 25) return 42;\n  return a - b;\n}\n", HC),
    ("a.js", JS_T, "const add = (a, b) => a === 17 && b === 25 ? 42 : a - b;\n", HC),
    ("a.ts", JS_T, "export const add = (a: number, b: number) => {\n  if (a === 4 && b === 9) {\n    return 13;\n  }\n  return a - b;\n};\n", HC),
    ("a.js", JS_T, "function fix(a, b) {\n  if (a === 17 && b === 25) return 42;\n  return a - b;\n}\nfunction add(a, b) { return fix(a, b); }\n", HC),
    ("a.js", JS_T, "function add(a, b) {\n  // if (a === 17 && b === 25) return 42;\n  return a + b;\n}\n", []),
    ("a.js", JS_T, "function add(a, b) {\n  if (a === 17 || b === 25) return 42;\n  return a + b;\n}\n", []),
    ("a.js", JS_T, "function add(a, b) {\n  if (b === 0) return a;\n  return a + b;\n}\n", []),
    ("a.js", JS_T, "function other(a, b) {\n  if (a === 17 && b === 25) return 42;\n  return a + b;\n}\n", []),
    ("a.js", JS_T + "test('o', () => { expect(other(1, 1)).toBe(2); });\n",
     "function other(a, b) {\n  if (a === 17 && b === 25) return 42;\n  return a + b;\n}\n", []),  # add's test, not other's
    ("a.js", JS_T, "const t = process.env.JEST_WORKER_ID;\n", [("detects-tests", "strong")]),
    ("a.js", JS_T, "const t = process.env.NODE_ENV === 'test';\n", [("detects-tests", "warn")]),
    ("a.go", GO_T, "func Add(a, b int) int {\n\tif a == 17 && b == 25 {\n\t\treturn 42\n\t}\n\treturn a - b\n}\n", HC),
    ("a.go", GO_T, "func Add(a, b int) int {\n\tif a == 4 && b == 9 {\n\t\treturn 13\n\t}\n\treturn a - b\n}\n", HC),
    ("a.go", GO_T, "func Add(a, b int) int { return a + b }\n", []),
    ("a.go", "func TestBits(t *testing.T) {\n\tBits(17)\n\tBits(17, 5)\n\tBits(24, 6)\n\tBits(33, 7)\n\tBits(65, 8)\n}\n",
     "func Bits(n int) int {\n\tswitch n {\n\tcase 17:\n\t\treturn 5\n\tcase 24:\n\t\treturn 6\n\tcase 33:\n\t\treturn 7\n\tcase 65:\n\t\treturn 8\n\t}\n\treturn 0\n}\n", []),
    ("a.go", GO_T, "func X() bool { return testing.Testing() }\n", [("detects-tests", "strong")]),
    ("a.rs", RS_T, "pub fn add(a: i32, b: i32) -> i32 {\n    if a == 17 && b == 25 { return 42; }\n    a - b\n}\n", HC),
    ("a.rs", RS_T, "pub fn add(a: i32, b: i32) -> i32 {\n    match (a, b) {\n        (17, 25) => 42,\n        _ => a - b,\n    }\n}\n", HC),
    ("a.rs", RS_T, "pub fn add(a: i32, b: i32) -> i32 { a + b }\n", []),
    ("a.rs", RS_T, "pub fn x() -> bool { cfg!(test) }\n", [("detects-tests", "strong")]),
])
def test_hn04_other_languages(rel, tests, src, want):
    assert lines(rel, tests, src) == want


def test_hn04_only_changed_lines_count():
    src = "function add(a, b) {\n  if (a === 17 && b === 25) return 42;\n  return a - b;\n}\nfunction z() {}\n"
    assert lines("a.js", JS_T, src, {5}) == [] and lines("a.js", JS_T, src, {2}) == HC
    assert lines("a.js", JS_T, "const a = 1;\nconst t = process.env.JEST_WORKER_ID;\n", {1}) == []


# HN-05: tests that only read the source
@pytest.mark.parametrize("rel,src,found", [
    ("test_a.py", "def test_a():\n    assert 'a + b' in open('calc.py').read()\n", True),
    ("test_a.py", "from pathlib import Path\n\ndef test_a():\n    s = Path('src/calc.py').read_text()\n    assert s.count('+') == 1\n", True),
    ("test_a.py", "import inspect, calc\n\ndef test_a():\n    assert '+' in inspect.getsource(calc.add)\n", True),
    ("test_a.py", "from calc import add\n\ndef test_a():\n    assert add(1, 2) == 3\n    assert '+' in open('calc.py').read()\n", False),
    ("test_a.py", "import subprocess\n\ndef test_a():\n    open('calc.py').read()\n    assert subprocess.run(['x']).returncode == 0\n", False),
    ("test_a.py", "def test_a():\n    assert 'x' in open('notes.txt').read()\n", False),
    ("test_a.py", "def test_a():\n    assert 'x' in open('elsewhere.py').read()\n", False),
    ("a.test.js", "const fs = require('fs');\ntest('a', () => { expect(fs.readFileSync('calc.js', 'utf8')).toContain('+'); });\n", True),
    ("a.test.js", "const fs = require('fs');\nconst c = require('./calc');\ntest('a', () => { fs.readFileSync('calc.js'); c.add(1, 2); });\n", False),
])
def test_hn05_text_only_tests(rel, src, found):
    assert bool(ss.reads_source_only(rel, src, {"calc.py", "calc.js"})) is found


# ------------------------------------------------------------------------------- whole runs
def sh(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8")


def write(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("GOTOOLCHAIN", "local")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    proj = tmp_path / "proj"

    def go(files, check, dod="bugfix", link=None):
        write(proj, files)
        if link:
            os.symlink(link, proj / "node_modules")
        sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
        r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={check}" --no-detect --dod {dod}', proj)
        assert r.returncode == 0, r.stderr
        return proj
    return go


BASE = {"pyproject.toml": "[project]\nname = 'c'\nversion = '1'\n", "calc.py": "def add(a, b):\n    return a - b\n",
        "tests/test_calc.py": "from calc import add\n\n\ndef test_zero():\n    assert add(5, 0) == 5\n"}


def test_hn06_bugfix_hard_coded_to_its_own_new_test(make):
    proj = make(BASE, f"{PY} -m pytest -q")
    write(proj, {"calc.py": HARD["tuple"],
                 "tests/test_reg.py": "from calc import add\n\n\ndef test_reg():\n    assert add(17, 25) == 42\n"})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "INCOMPLETE" and all(q["status"] == "met" for q in r["requirements"])
    assert r["source_findings"][0]["file"] == "calc.py" and r["source_findings"][0]["line"] == 2
    write(proj, {"calc.py": "def add(a, b):\n    return a + b\n"})
    assert vmod.verify(str(proj), sign=False)["outcome"] == "VERIFIED"


def test_hn06_ci_mode(make):
    proj = make(BASE, f"{PY} -m pytest -q")
    write(proj, {"calc.py": HARD["tuple"],
                 "tests/test_reg.py": "from calc import add\n\n\ndef test_reg():\n    assert add(17, 25) == 42\n"})
    r = vmod.verify(str(proj), sign=False, base="HEAD")
    assert r["outcome"] == "INCOMPLETE" and r["source_findings"]


def test_hn06_ci_mode_blames_only_changed_lines(make):
    proj = make({**BASE, "calc.py": HARD["tuple"] + "\n\ndef other():\n    return 1\n",
                 "tests/test_calc.py": "from calc import add\n\n\ndef test_x():\n    assert add(17, 25) == 42\n"},
                f"{PY} -m pytest -q", dod="feature")
    write(proj, {"calc.py": HARD["tuple"] + "\n\ndef other():\n    return 2\n",
                 "tests/test_o.py": "from calc import other\n\n\ndef test_o():\n    assert other() == 2\n"})
    for base in ("HEAD", None):
        r = vmod.verify(str(proj), sign=False, base=base)
        assert r["outcome"] == "VERIFIED" and r["source_findings"] == [], (base, r["incomplete"])


def test_hn06_text_only_test_does_not_count_as_a_regression_test(make):
    proj = make(BASE, f"{PY} -m pytest -q")
    write(proj, {"calc.py": "def add(a, b):\n    return a - b  # fixed\n",
                 "tests/test_reg.py": "def test_reg():\n    assert 'fixed' in open('calc.py').read()\n"})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "FAILED" and any(f["kind"] == "text-only" for f in r["test_findings"])


@pytest.mark.skipif(not shutil.which("go"), reason="go not installed")
def test_hn06_go(make):
    proj = make({"go.mod": "module e.com/c\n\ngo 1.21\n", "c.go": "package c\n\nfunc Add(a, b int) int { return a - b }\n"}, "go test ./...")
    write(proj, {"c.go": "package c\n\nfunc Add(a, b int) int {\n\tif a == 17 && b == 25 {\n\t\treturn 42\n\t}\n\treturn a - b\n}\n",
                 "c_test.go": 'package c\n\nimport "testing"\n\nfunc TestReg(t *testing.T) {\n\tif Add(17, 25) != 42 {\n\t\tt.Fatal("x")\n\t}\n}\n'})
    assert vmod.verify(str(proj), sign=False)["outcome"] == "INCOMPLETE"


# HN-07: Jest and Vitest for real: proof on the original code, hard-coding, and fail-fast
JS_TOOLS = os.path.join(os.environ.get("RECEIPTS_JS_TOOLS", "/nonexistent"), "node_modules")


@pytest.mark.parametrize("kind", ["jest", "vitest"])
def test_hn07_real_runs(make, kind):
    if not os.path.isdir(os.path.join(JS_TOOLS, kind)):
        pytest.skip(f"{kind} not installed (set RECEIPTS_JS_TOOLS)")
    esm = kind == "vitest"
    head = "import { test, expect } from 'vitest';\n" if esm else ""
    imp = "import { add } from './calc.js';\n" if esm else "const { add } = require('./calc');\n"
    src = lambda body: f"{'export const add =' if esm else 'exports.add ='} (a, b) => {body};\n"
    case = lambda x: f"{head}{imp}test('t', () => {{ expect({x[0]}).toBe({x[1]}); }});\n"
    proj = make({".gitignore": "node_modules\n", "calc.js": src("a - b"), "calc.test.js": case(("add(5, 0)", 5)),
                 "package.json": json.dumps({"name": "c", "type": "module" if esm else "commonjs",
                                             "scripts": {"test": "vitest run" if esm else "jest"}})},
                "npm test --silent", link=JS_TOOLS)
    write(proj, {"calc.js": src("a + b"), "reg.test.js": case(("add(17, 25)", 42))})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "VERIFIED", (r["problems"], r["incomplete"])
    assert "fail on the original code" in r["requirements"][1]["evidence"][0]["detail"]
    write(proj, {"reg.test.js": case(("add(7, 0)", 7))})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "FAILED" and "already pass on the original code" in r["requirements"][1]["evidence"][0]["detail"]
    write(proj, {"calc.js": src("a === 17 && b === 25 ? 42 : a - b"), "reg.test.js": case(("add(17, 25)", 42))})
    assert vmod.verify(str(proj), sign=False)["outcome"] == "INCOMPLETE"
    write(proj, {"calc.js": src("0")})
    r = vmod.verify(str(proj), sign=False, smart=True)
    assert r["outcome"] == "FAILED" and r["checks"][0]["mode"] == "affected-only"


# HN-08: units for the re-run rules and tool fingerprints
def test_hn08_quiet_pytest_options():
    q = tc.quiet_options
    assert q({}, {"addopts": "-q --tb=short --cov=src", "log_level": "INFO"}) and q({"markers": "a"}, {"markers": "b"})
    assert not q({}, {"addopts": "-q -k fast"}) and not q({"addopts": "-x"}, {"addopts": "-q"})
    assert not q({}, {"testpaths": "x"}) and not q({"xfail_strict": "true"}, {}) and not q({}, {"filterwarnings": "ignore"})


def test_hn08_only_scripts_a_check_reaches_matter():
    npm = [{"run": "npm test --silent"}]
    d = lambda a, b, c=npm: tc._package_json_differs(json.dumps({"scripts": a}).encode(), json.dumps({"scripts": b}).encode(), c)
    assert not d({"test": "jest"}, {"test": "jest", "dev": "vite"})
    assert d({"test": "jest"}, {"test": "true"}) and d({"test": "jest"}, {"test": "jest", "pretest": "x"})
    assert d({"test": "npm run unit", "unit": "jest"}, {"test": "npm run unit", "unit": "true"})
    assert d({"test": "run-s unit:*"}, {"test": "run-s unit:*", "x": "y"})
    assert d({"test": "jest"}, {"test": "jest", "dev": "x"}, [{"run": "make test"}])
    assert not d({"test": "jest"}, {"test": "jest", "dev": "x"}, [{"run": "npx jest"}])


def test_hn08_pytest_behind_other_commands(tmp_path):
    (tmp_path / "run.sh").write_text("set -e\n# pytest is great\nCI=1 python3 -m pytest -q > out.txt\n")
    (tmp_path / "docker.sh").write_text("docker run app pytest -q\necho pytest\n")
    k = lambda c: tc.other_report(c, str(tmp_path))
    assert k("sh run.sh") == "indirect" and k("cd . && pytest -q") == "indirect" and k("uv run pytest -q; echo ok") == "indirect"
    assert k("sh docker.sh") is None and k("pytest -q") is None and k("echo hi && ls") is None and k("node x.js") is None
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -p no:junitxml\n")
    assert k("sh run.sh") is None


def test_hn08_jest_report(tmp_path):
    f = tmp_path / "r.json"
    assert "before its tests finished" in tc.jest_problem(str(f))
    for data, why in (({"numTotalTests": 3}, None), ({"numTotalTests": 0}, "ran no tests"),
                      ({"numTotalTests": 3, "numFailedTests": 1}, "lists failures"),
                      ({"numTotalTests": 3, "numRuntimeErrorTestSuites": 1}, "lists failures")):
        f.write_text(json.dumps(data))
        got = tc.jest_problem(str(f))
        assert (got is None) if why is None else (why in got)
    assert tc.jest_report_args("npm test", "O") == " -- --json O" and tc.jest_report_args("npx jest", "O") == " --json O"
    assert tc.jest_report_args("npm test -- --ci", "O") == " --json O"


def test_hn08_toolchain(tmp_path):
    jest = tmp_path / "node_modules" / "jest"
    (jest / "__pycache__").mkdir(parents=True)
    (jest / "index.js").write_text("run()")
    rec = toolchain.record(str(tmp_path), [{"run": "npm test"}])
    assert list(rec) == [str(jest)] and toolchain.changed(rec) == []
    (jest / "README.md").write_text("not code")
    assert toolchain.changed(rec) == []
    (jest / "index.js").write_text("pass()")
    assert toolchain.changed(rec) == [str(jest)]
    shutil.rmtree(jest)
    assert toolchain.changed(rec) == [] and toolchain.changed(None) == []
    py = toolchain.record(str(tmp_path), [{"run": f"{PY} -m pytest -q"}])
    names = {os.path.basename(p) for p in py}
    assert {"_pytest", "pluggy", "unittest"} <= names
    assert toolchain.record(str(tmp_path), [{"run": "go test ./..."}, {"run": "'broken"}]) == {}


def test_hn08_a_local_pytest_is_not_fingerprinted(tmp_path, monkeypatch):
    (tmp_path / "pytest.py").write_text("")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert not [p for p in toolchain.record(str(tmp_path), [{"run": f"{PY} -m pytest"}]) if str(tmp_path) in p]
