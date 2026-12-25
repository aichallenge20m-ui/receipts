"""v0.13 runner adapters: fail-fast and the fails-on-original-code proof for Go, JavaScript and Rust.

Tests RA-01..RA-09. Go, Node and cargo tests use the real toolchains and are skipped when one is missing;
Jest/Vitest are covered at the command level (they aren't installed in CI).
"""

import os
import shutil
import subprocess
import sys

import pytest

from receipts import contract as ct
from receipts import runners
from receipts import verify as vmod

PY = sys.executable
needs_go = pytest.mark.skipif(not shutil.which("go"), reason="go not installed")
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
needs_cargo = pytest.mark.skipif(not shutil.which("cargo"), reason="cargo not installed")


def sh(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8")


def write(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("GOTOOLCHAIN", "local")
    monkeypatch.setenv("GOFLAGS", "-mod=mod")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return tmp_path


def make(env, files, check, dod="bugfix", prep=None):
    proj = env / "proj"
    write(proj, {".gitignore": "target/\nnode_modules/\n", **files})
    if prep:
        assert sh(prep, proj).returncode == 0
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={check}" --dod {dod}', proj)
    assert r.returncode == 0, r.stderr + r.stdout
    return proj, r.stdout


def proof(r):
    return next(q for q in r["requirements"] if any(e["type"] == "fails_on_baseline" for e in q["evidence"]))


def has_proof(proj):
    c = ct.load_json(ct.paths(str(proj))[1])
    return any(e["type"] == "fails_on_baseline" for q in c["requirements"] for e in q["evidence"])


# ------------------------------------------------------------------ Go fixture
GO = {
    "go.mod": "module example.com/calc\n\ngo 1.21\n",
    "calc/calc.go": "package calc\n\nfunc Add(a, b int) int { return a - b }\n",
    "calc/calc_test.go": 'package calc\n\nimport "testing"\n\nfunc TestZero(t *testing.T) {\n'
                         '\tif Add(1, 0) != 1 {\n\t\tt.Fatal("bad")\n\t}\n}\n',
    "app/app.go": 'package app\n\nimport "example.com/calc/calc"\n\nfunc Twice(a int) int { return calc.Add(a, a) }\n',
    "app/app_test.go": 'package app\n\nimport "testing"\n\nfunc TestTwiceZero(t *testing.T) {\n'
                       '\tif Twice(0) != 0 {\n\t\tt.Fatal("bad")\n\t}\n}\n',
    "strs/strs.go": "package strs\n\nfunc Up(s string) string { return s }\n",
    "strs/strs_test.go": 'package strs\n\nimport "testing"\n\nfunc TestUp(t *testing.T) {\n'
                         '\tif Up("a") != "a" {\n\t\tt.Fatal("bad")\n\t}\n}\n',
    "misc/misc.go": "package misc\n\nfunc One() int { return 1 }\n",
    "misc/misc_test.go": 'package misc\n\nimport "testing"\n\nfunc TestOne(t *testing.T) {\n'
                         '\tif One() != 1 {\n\t\tt.Fatal("bad")\n\t}\n}\n',
}
GO_FIX = "package calc\n\nfunc Add(a, b int) int { return a + b }\n"
GO_REG = 'package calc\n\nimport "testing"\n\nfunc TestRegAdd(t *testing.T) {\n\tif Add(2, 3) != 5 {\n\t\tt.Fatal("2+3")\n\t}\n}\n'


# RA-01: Go affected packages follow imports inside the module
@needs_go
def test_ra01_go_affected_packages_follow_imports(env):
    proj = env / "g"
    write(proj, GO)
    files = sorted(GO)
    tests, why = runners.GoTest.affected(str(proj), files, ["calc/calc.go"])
    assert why is None and tests == ["app", "calc"]
    assert runners.GoTest.affected(str(proj), files, ["README.md"])[0] is None
    assert runners.GoTest.affected(str(proj), files, ["gone.go"])[1] == "gone.go was deleted"
    cmd = runners.subset_command(runners.GoTest, "go test -v ./...", tests, str(proj))
    assert cmd == "go test -v -failfast ./app ./calc"


def test_ra01_go_only_plain_whole_module_commands():
    m = lambda c: runners.GoTest.matches(c, ".")
    assert m("go test ./...") and m("go test -race ./...")
    assert not m("go test ./calc") and not m("go test -run TestX ./...") and not m("go test ./... | tee x")


# RA-02: Go fail-fast inside verify, then the proof
@needs_go
def test_ra02_go_fail_fast_and_proof(env):
    proj, out = make(env, GO, "go test ./...")
    assert has_proof(proj)
    write(proj, {"calc/calc.go": "package calc\n\nfunc Add(a, b int) int { return 0 }\n"})
    r = vmod.verify(str(proj), sign=False, smart=True)
    c = r["checks"][0]
    assert r["outcome"] == "FAILED" and c["mode"] == "affected-only" and c["selected"] == ["app", "calc"]
    write(proj, {"calc/calc.go": GO_FIX, "calc/reg_test.go": GO_REG})
    r = vmod.verify(str(proj), sign=False, smart=True)
    assert r["outcome"] == "VERIFIED", r["problems"]
    assert proof(r)["status"] == "met"


@needs_go
def test_ra03_go_test_that_passes_on_original_or_needs_new_code(env):
    proj, _ = make(env, GO, "go test ./...")
    write(proj, {"calc/calc.go": GO_FIX, "calc/reg_test.go": GO_REG.replace("Add(2, 3) != 5", "Add(0, 0) != 0")})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "FAILED" and proof(r)["status"] == "unmet"
    write(proj, {"calc/calc.go": GO_FIX + "\nfunc Sum(xs ...int) int { return 5 }\n",
                 "calc/reg_test.go": GO_REG.replace("Add(2, 3)", "Sum(2, 3)")})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "INCOMPLETE" and proof(r)["status"] == "incomplete"
    assert "compile" in proof(r)["evidence"][0]["detail"]


# ------------------------------------------------------------------ Node fixture
NODE = {
    "package.json": '{"name": "calc", "version": "1.0.0", "scripts": {"test": "node --test"}}\n',
    "src/calc.js": "exports.add = (a, b) => a - b;\n",
    "src/strs.js": "exports.up = (s) => s.toUpperCase();\n",
    "test/calc.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\n"
                         "const { add } = require('../src/calc');\ntest('zero', () => assert.strictEqual(add(1, 0), 1));\n",
    "test/strs.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\n"
                         "const { up } = require('../src/strs');\ntest('up', () => assert.strictEqual(up('a'), 'A'));\n",
    "test/misc.test.js": "const test = require('node:test');\ntest('nothing', () => {});\n",
}
NODE_FIX = "exports.add = (a, b) => a + b;\n"
NODE_REG = ("const test = require('node:test');\nconst assert = require('node:assert');\n"
            "const { add } = require('../src/calc');\ntest('reg', () => assert.strictEqual(add(2, 3), 5));\n")


@needs_node
def test_ra04_node_affected_files_and_npm_script(env):
    proj = env / "n"
    write(proj, NODE)
    files = sorted(NODE)
    assert runners.for_command("npm test", str(proj)) is runners.NodeTest
    tests, why = runners.NodeTest.affected(str(proj), files, ["src/calc.js"])
    assert why is None and tests == ["test/calc.test.js"]
    assert runners.subset_command(runners.NodeTest, "npm test", tests, str(proj)) == "node --test test/calc.test.js"
    assert runners.NodeTest.affected(str(proj), files, ["package.json"])[0] is None
    write(proj, {"package.json": '{"scripts": {"test": "node --test test/calc.test.js"}}'})
    assert runners.for_command("npm test", str(proj)) is None  # a path in the script: can't subset safely


@needs_node
def test_ra05_node_fail_fast_and_proof(env):
    proj, _ = make(env, NODE, "node --test")
    assert has_proof(proj)
    write(proj, {"src/calc.js": "exports.add = () => 0;\n"})
    r = vmod.verify(str(proj), sign=False, smart=True)
    c = r["checks"][0]
    assert r["outcome"] == "FAILED" and c["mode"] == "affected-only" and c["selected"] == ["test/calc.test.js"]
    write(proj, {"src/calc.js": NODE_FIX, "test/reg.test.js": NODE_REG})
    r = vmod.verify(str(proj), sign=False, smart=True)
    assert r["outcome"] == "VERIFIED", r["problems"]


@needs_node
def test_ra06_node_vacuous_and_new_code_tests(env):
    proj, _ = make(env, NODE, "npm test")
    write(proj, {"src/calc.js": NODE_FIX, "test/reg.test.js": NODE_REG.replace("add(2, 3), 5", "add(0, 0), 0")})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "FAILED" and proof(r)["status"] == "unmet"
    write(proj, {"src/sum.js": "exports.sum = (...x) => x.reduce((a, b) => a + b, 0);\n",
                 "test/reg.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\n"
                                     "const { sum } = require('../src/sum');\ntest('s', () => assert.strictEqual(sum(2, 3), 5));\n"})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "INCOMPLETE" and proof(r)["status"] == "incomplete"


# ------------------------------------------------------------------ Rust fixture
RUST = {
    "Cargo.toml": '[package]\nname = "calc"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 { a - b }\n",
    "tests/existing.rs": "#[test]\nfn zero() { assert_eq!(calc::add(1, 0), 1); }\n",
}
RUST_FIX = "pub fn add(a: i32, b: i32) -> i32 { a + b }\n"


@needs_cargo
def test_ra07_rust_proof(env):
    proj, _ = make(env, RUST, "cargo test -q", prep="cargo generate-lockfile --offline")
    assert has_proof(proj)
    write(proj, {"src/lib.rs": RUST_FIX, "tests/reg.rs": "#[test]\nfn reg() { assert_eq!(calc::add(2, 3), 5); }\n"})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "VERIFIED", r["problems"]
    write(proj, {"tests/reg.rs": "#[test]\nfn reg() { assert_eq!(calc::add(0, 0), 0); }\n"})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "FAILED" and proof(r)["status"] == "unmet"
    write(proj, {"src/lib.rs": RUST_FIX + "pub fn sum(x: &[i32]) -> i32 { x.iter().sum() }\n",
                 "tests/reg.rs": "#[test]\nfn reg() { assert_eq!(calc::sum(&[2, 3]), 5); }\n"})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "INCOMPLETE" and "compile" in proof(r)["evidence"][0]["detail"]


def test_ra07_rust_has_no_fail_fast():
    assert runners.CargoTest.fail_fast is False
    assert runners.CargoTest.matches("cargo test --release", ".")
    assert not runners.CargoTest.matches("cargo test --test reg", ".") and not runners.CargoTest.matches("cargo test foo", ".")


# ------------------------------------------------------------------ Jest / Vitest (command level)
def test_ra08_jest_and_vitest_commands(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts": {"test": "jest --ci", "unit": "vitest run"}}')
    root = str(tmp_path)
    assert runners.for_command("npm test", root) is runners.Jest
    assert runners.for_command("npm run unit", root) is runners.Vitest
    assert runners.subset_command(runners.Jest, "npm test", ["src/a.js"], root) == \
        "npx jest --ci --bail --passWithNoTests --findRelatedTests src/a.js"
    assert runners.subset_command(runners.Vitest, "npx vitest run", ["src/a.ts"], root) == \
        "npx vitest related --run --bail=1 --passWithNoTests src/a.ts"
    assert runners.Jest.baseline_command("npx jest", ["t/a.test.js"], root) == "npx jest --runTestsByPath t/a.test.js"
    assert runners.Vitest.baseline_command("npx vitest run", ["a.test.ts"], root) == "npx vitest run a.test.ts"
    for bad in ("npx jest src", "npx jest -t name", "npx vitest run x.test.ts", "jest && rm -rf x"):
        assert runners.for_command(bad, root) is None, bad
    assert runners.Jest.affected(root, ["a.js"], ["a.js"]) == (["a.js"], None)
    assert runners.Jest.affected(root, ["a.js"], ["a.css"])[0] is None


# RA-09: reading a baseline run is conservative for every runner
@pytest.mark.parametrize("runner,code,out,state", [
    (runners.GoTest, 1, "--- FAIL: TestReg\nFAIL", "ok"),
    (runners.GoTest, 0, "ok  example.com/calc", "fail"),
    (runners.GoTest, 0, "testing: warning: no tests to run\nok", "missing"),
    (runners.GoTest, 1, "# example.com/calc\ncalc/reg_test.go:5: undefined: Sum\nFAIL [build failed]", "missing"),
    (runners.GoTest, 2, "something odd", "missing"),
    (runners.NodeTest, 1, "not ok 1 - reg", "ok"),
    (runners.NodeTest, 0, "ok 1 - reg", "fail"),
    (runners.NodeTest, 1, "Error: Cannot find module '../src/sum'", "missing"),
    (runners.Jest, 1, "FAIL a.test.js\n  ● Test suite failed to run", "missing"),
    (runners.Vitest, 1, "Error: Failed to resolve import \"./sum\"", "missing"),
    (runners.CargoTest, 101, "test result: FAILED. 0 passed; 1 failed", "ok"),
    (runners.CargoTest, 0, "test result: ok. 1 passed", "fail"),
    (runners.CargoTest, 101, "error[E0425]: cannot find function `sum`", "missing"),
    (runners.CargoTest, 101, "thread panicked somewhere else", "missing"),
])
def test_ra09_classification(runner, code, out, state):
    assert runner.classify(code, out, ["t"])[0] == state


def test_ra09_unsupported_commands_get_no_proof_or_fail_fast():
    for cmd in ("make test", "go test ./... {holdout}", "python3 -m pytest tests", "yarn build"):
        assert runners.for_command(cmd, ".") is None, cmd


def test_ra09_cargo_test_failure_summary_is_not_a_compile_error():
    out = "test reg ... FAILED\ntest result: FAILED. 0 passed; 1 failed\nerror: test failed, to rerun pass `--test reg`"
    assert runners.CargoTest.classify(101, out, ["tests/reg.rs"])[0] == "ok"


# ------------------------------------------------------------------ gaps found by mutation testing
def test_ra10_go_filters_and_exact_run_pattern(tmp_path):
    assert not runners.GoTest.matches("go test -run=TestX ./...", ".")
    assert not runners.GoTest.matches("go test -skip=TestX ./...", ".")
    write(tmp_path, {"calc/reg_test.go": GO_REG + "\nfunc TestRegB(t *testing.T) {}\n"})
    cmd = runners.GoTest.baseline_command("go test -v -failfast ./...", ["calc/reg_test.go"], str(tmp_path))
    assert cmd == "go test -v -count=1 -run " + runners.quote("^(TestRegAdd|TestRegB)$") + " ./calc"
    write(tmp_path, {"calc/none_test.go": "package calc\n"})
    assert runners.GoTest.baseline_command("go test ./...", ["calc/none_test.go"], str(tmp_path)) is None


def test_ra10_go_manifest_change_runs_everything(tmp_path):
    write(tmp_path, GO)
    tests, why = runners.GoTest.affected(str(tmp_path), sorted(GO), ["go.mod"])
    assert tests is None and why == "go.mod is not a Go file"


def test_ra10_shell_and_extra_arguments_are_refused(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts": {"test": "node --test"}}')
    root = str(tmp_path)
    assert runners.for_command("npm test", root) is runners.NodeTest
    assert runners.for_command("npm test test/a.test.js", root) is None
    assert runners.for_command("node --test --x=$(touch y)", root) is None
    assert runners.for_command("cargo test --features=`id`", root) is None
    assert not runners.CargoTest.matches("cargo test --lib", ".")


def test_ra10_node_majority_runs_everything(tmp_path):
    files = {"src/a.js": "exports.a = 1;\n",
             "t/one.test.js": "require('../src/a');\n", "t/two.test.js": "require('../src/a');\n",
             "t/three.test.js": "\n"}
    write(tmp_path, files)
    tests, why = runners.NodeTest.affected(str(tmp_path), sorted(files), ["src/a.js"])
    assert tests is None and why == "the change affects 2 of 3 test files"


def test_ra10_proof_needs_the_runners_language(env):
    proj = env / "p"
    write(proj, {"pyproject.toml": "[project]\nname='x'\n", "calc.py": "x = 1\n"})
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests=node --test" --dod bugfix', proj)
    assert r.returncode == 0 and not has_proof(proj)
    assert "no javascript project was detected" in r.stdout


@needs_node
def test_ra11_node_proof_links_installed_dependencies(env):
    files = {**NODE, "src/calc.js": "const lib = require('fakelib');\nexports.add = (a, b) => lib.sub(a, b);\n"}
    proj, _ = make(env, files, "node --test")
    write(proj, {"node_modules/fakelib/index.js": "exports.sub = (a, b) => a - b;\nexports.add = (a, b) => a + b;\n",
                 "node_modules/fakelib/package.json": '{"name": "fakelib", "main": "index.js"}'})
    write(proj, {"src/calc.js": "const lib = require('fakelib');\nexports.add = (a, b) => lib.add(a, b);\n",
                 "test/reg.test.js": NODE_REG})
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "VERIFIED", r["problems"]
    assert proof(r)["status"] == "met"


@needs_cargo
def test_ra12_rust_helper_module_target_dir_and_note(env):
    proj, _ = make(env, RUST, "cargo test -q", prep="cargo generate-lockfile --offline")
    write(proj, {"src/lib.rs": RUST_FIX,
                 "tests/common/mod.rs": "pub fn five() -> i32 { 5 }\n",
                 "tests/reg.rs": "mod common;\n#[test]\nfn reg() { assert_eq!(calc::add(2, 3), common::five()); }\n"})
    r = vmod.verify(str(proj), sign=False, smart=True)
    assert r["outcome"] == "VERIFIED", r["problems"]
    assert any("Rust compiles the whole crate" in n for n in r["smart"]["notes"])
    assert os.path.isdir(env / "home" / "cargo-target")


def test_ra13_pytest_subset_with_no_tests_falls_back_to_full_run(env, monkeypatch):
    proj = env / "py"
    write(proj, {"pyproject.toml": "[project]\nname='x'\n", "calc.py": "def add(a, b):\n    return a + b\n",
                 "tests/test_uses.py": "import calc  # no tests here\n",
                 "tests/test_one.py": "def test_one():\n    assert 1\n",
                 "tests/test_two.py": "def test_two():\n    assert 2\n"})
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    assert sh(f'{PY} -m receipts init -t "Tidy add" -c "tests={PY} -m pytest -q" --no-detect', proj).returncode == 0
    write(proj, {"calc.py": "def add(a, b):\n    return b + a\n"})
    r = vmod.verify(str(proj), sign=False, smart=True)
    assert r["outcome"] == "VERIFIED", r["problems"]
    assert not r["checks"][0].get("mode")


def test_ra14_pytest_proof_keeps_0_12_file_selection(env, monkeypatch):
    # A new file under tests/ that isn't named test_*.py is still passed to pytest, as before 0.13.
    proj = env / "py2"
    write(proj, {"pyproject.toml": "[project]\nname='x'\n", "calc.py": "def add(a, b):\n    return a - b\n",
                 "tests/test_calc.py": "from calc import add\n\ndef test_zero():\n    assert add(1, 0) == 1\n"})
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    assert sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect --dod bugfix', proj).returncode == 0
    write(proj, {"calc.py": "def add(a, b):\n    return a + b\n",
                 "tests/regression.py": "from calc import add\n\ndef test_reg():\n    assert add(2, 3) == 5\n"})
    r = vmod.verify(str(proj), sign=False)
    assert proof(r)["status"] == "met", proof(r)
