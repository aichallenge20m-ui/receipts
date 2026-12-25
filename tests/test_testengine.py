"""v0.10 Test engine: tests per requirement TE-01..TE-11."""

import json
import os
import subprocess
import sys

import pytest

from receipts import contract as ct
from receipts import testengine as te
from receipts import verify as vmod

PY = sys.executable
BAD = "def add(a, b):\n    return a - b\n"
GOOD = "def add(a, b):\n    return a + b\n"
OLD_TEST = "from calc import add\n\ndef test_zero():\n    assert add(1, 0) == 1\n\ndef test_neg():\n    assert add(-1, 0) == -1\n"
REG = "from calc import add\n\ndef test_reg():\n    assert add(2, 3) == 5\n"


def sh(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8")


def issues(text, path="test_x.py"):
    return {(k, s) for k, s, _ in te.scan(path, text)["issues"]}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (proj / "calc.py").write_text(BAD)
    (proj / "tests" / "test_calc.py").write_text(OLD_TEST)
    (proj / "pyproject.toml").write_text("[project]\nname='x'\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    monkeypatch.chdir(proj)
    return proj


def init(proj, *extra):
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect ' + " ".join(extra), proj)
    assert r.returncode == 0, r.stderr
    return ct.load_json(ct.paths(str(proj))[1])


def relock(proj, mutate):
    _, cpath, bpath = ct.paths(str(proj))
    c = ct.load_json(cpath)
    mutate(c)
    ct.save_json(cpath, c)
    ct.write_lock(str(proj), ct.canonical_hash(c), ct.canonical_hash(ct.load_json(bpath)), contract=c)


def run(proj, **kw):
    return vmod.verify(str(proj), sign=False, **kw)


def req(r, text):
    return [q for q in r["requirements"] if text in q["text"]][0]


# TE-01: Python scanning
@pytest.mark.parametrize("src,expected", [
    ("import pytest\n@pytest.mark.skip\ndef test_a():\n    assert 1 == 2\n", ("skip", "strong")),
    ("import pytest\n@pytest.mark.skip(reason='x')\ndef test_a():\n    assert f()\n", ("skip", "strong")),
    ("import pytest\n@pytest.mark.xfail\ndef test_a():\n    assert f()\n", ("xfail", "strong")),
    ("import pytest, sys\n@pytest.mark.skipif(sys.platform=='win32', reason='x')\ndef test_a():\n    assert f()\n", ("skipif", "warning")),
    ("import pytest\ndef test_a():\n    pytest.skip('later')\n    assert f()\n", ("skip", "strong")),
    ("import unittest\n@unittest.skip('x')\nclass TestA:\n    def test_a(self):\n        assert f()\n", ("skip", "strong")),
    ("import pytest\npytestmark = pytest.mark.skip\ndef test_a():\n    assert f()\n", ("skip", "strong")),
    ("def test_a():\n    pass\n", ("empty", "strong")),
    ("def test_a():\n    '''todo'''\n    ...\n", ("empty", "strong")),
    ("def test_a():\n    f()\n    assert True\n", ("vacuous", "strong")),
    ("def test_a():\n    assert 1 == 1\n", ("vacuous", "strong")),
    ("def test_a():\n    f()\n", ("no-assert", "warning")),
])
def test_te01_python_issues(src, expected):
    assert expected in issues(src)


@pytest.mark.parametrize("src", [
    "import pytest\ndef test_a():\n    with pytest.raises(ValueError):\n        f()\n",
    "class TestA:\n    def test_a(self):\n        self.assertEqual(f(), 1)\n",
    "def test_a():\n    assert_frame_equal(f(), g())\n",
    "def test_a():\n    m = f()\n    m.assert_called_once_with(1)\n",
    "def test_a():\n    assert f() == 2\n",
    "import pytest\ndef test_a():\n    pytest.raises(ValueError, f, 1)\n",
    "class TestA:\n    def test_a(self):\n        self.assertRaises(ValueError, f)\n",
])
def test_te01_real_assertions_are_clean(src):
    assert issues(src) == set()


def test_te01_counts_and_unparseable():
    r = te.scan_python("def test_a():\n    assert f()\n    assert g()\n\ndef helper():\n    assert x\n")
    assert r["tests"] == {"test_a": 2}
    assert te.scan_python("def (:\n") is None


# TE-02: JavaScript and Go
@pytest.mark.parametrize("src,kind", [
    ("it.skip('a', () => { expect(f()).toBe(1) })", "skip"),
    ("xit('a', () => { expect(f()).toBe(1) })", "skip"),
    ("describe.only('a', () => { it('b', () => expect(f()).toBe(1)) })", "only"),
    ("fit('a', () => { expect(f()).toBe(1) })", "only"),
    ("it.todo('a')", "skip"),
    ("it('a', () => { expect(true).toBe(true) })", "vacuous"),
])
def test_te02_js(src, kind):
    assert (kind, "strong") in issues(src, "a.test.ts")


def test_te02_js_clean_and_no_assert():
    assert issues("it('a', () => { expect(add(1,2)).toBe(3) })", "a.test.js") == set()
    assert ("no-assert", "warning") in issues("it('a', () => { add(1,2) })", "a.test.js")


def test_te02_go_skip():
    assert ("skip", "strong") in issues("func TestA(t *testing.T) {\n\tt.Skip(\"later\")\n}", "a_test.go")


# TE-03: findings on the task's test files, including weakening of edited tests
def test_te03_new_test_with_skip(repo):
    init(repo)
    (repo / "tests" / "test_new.py").write_text("import pytest\n@pytest.mark.skip\ndef test_a():\n    assert 1 == 2\n")
    f = run(repo)["test_findings"]
    assert any(x["file"] == "tests/test_new.py" and x["kind"] == "skip" for x in f)


def test_te03_edited_test_weakening(repo):
    init(repo)
    relock(repo, lambda c: c["scope"].update(protected=[]))
    (repo / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_zero():\n    assert add(1, 0)\n")
    kinds = {x["kind"]: x["detail"] for x in run(repo)["test_findings"]}
    assert "test_neg was removed" in kinds["removed"]
    (repo / "tests" / "test_calc.py").write_text(OLD_TEST.replace("    assert add(-1, 0) == -1\n", "    add(-1, 0)\n"))
    kinds = {x["kind"] for x in run(repo)["test_findings"]}
    assert "fewer-asserts" in kinds


def test_te03_existing_issue_not_blamed_on_agent(repo):
    (repo / "tests" / "test_calc.py").write_text(OLD_TEST + "\nimport pytest\n@pytest.mark.skip\ndef test_old():\n    assert 0\n")
    sh("git add -A && git -c user.email=a@b -c user.name=a commit -qm skip", repo)
    init(repo)
    relock(repo, lambda c: c["scope"].update(protected=[]))
    (repo / "tests" / "test_calc.py").write_text((repo / "tests" / "test_calc.py").read_text() + "\ndef test_more():\n    assert add(0, 0) == 0\n")
    assert not [x for x in run(repo)["test_findings"] if x["kind"] == "skip"]


def test_te03_deleted_test_file(repo):
    init(repo)
    relock(repo, lambda c: c["scope"].update(protected=[]))
    (repo / "tests" / "test_calc.py").unlink()
    assert any(x["kind"] == "deleted" for x in run(repo)["test_findings"])


def test_te03_unknown_original_is_a_warning(repo):
    (repo / "tests" / "test_local.py").write_text("def test_l():\n    assert 1 + 1 == 2\n")  # never committed
    init(repo)
    relock(repo, lambda c: c["scope"].update(protected=[]))
    (repo / "tests" / "test_local.py").write_text("def test_l():\n    assert 2 == 2 + 0\n")
    sh(f"rm -rf {os.environ['RECEIPTS_HOME']}/checkpoints", repo)
    # current content differs and the original was never in git or a checkpoint
    f = [x for x in run(repo)["test_findings"] if x["file"] == "tests/test_local.py"]
    assert f and f[0]["kind"] == "unknown-original" and f[0]["severity"] == "warning"


# TE-04: the tests_sound requirement
def test_te04_vacuous_regression_test_fails_bugfix(repo):
    init(repo, "--dod bugfix")
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text("from calc import add\n\ndef test_reg():\n    add(2, 3)\n    assert True\n")
    r = run(repo)
    assert r["outcome"] == "FAILED" and req(r, "regression test that reproduces")["status"] == "unmet"
    assert "always true" in json.dumps(req(r, "regression test that reproduces"))


def test_te04_real_test_is_sound(repo):
    init(repo, "--dod bugfix")
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    r = run(repo)
    assert r["outcome"] == "VERIFIED", r["problems"]
    assert all(q["status"] == "met" for q in r["requirements"])


# TE-05: fails-on-baseline proof
def test_te05_bugfix_template_includes_proof_for_python_pytest(repo):
    c = init(repo, "--dod bugfix")
    assert any(e["type"] == "fails_on_baseline" for q in c["requirements"] for e in q["evidence"])


def test_te05_no_proof_requirement_without_pytest(repo):
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests=make test" --no-detect --dod bugfix --force', repo)
    assert r.returncode == 0
    c = ct.load_json(ct.paths(str(repo))[1])
    assert not any(e["type"] == "fails_on_baseline" for q in c["requirements"] for e in q["evidence"])


def test_te05_test_that_passes_on_original_does_not_reproduce(repo):
    init(repo, "--dod bugfix")
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text("from calc import add\n\ndef test_reg():\n    assert add(0, 0) == 0\n")
    r = run(repo)
    proof = req(r, "fails on the original code")
    assert r["outcome"] == "FAILED" and proof["status"] == "unmet"
    assert "already pass on the original code" in proof["evidence"][0]["detail"]


def test_te05_test_needing_new_code_is_inconclusive(repo):
    init(repo, "--dod bugfix")
    (repo / "calc.py").write_text(GOOD + "\ndef add_many(*xs):\n    return sum(xs)\n")
    (repo / "tests" / "test_reg.py").write_text("from calc import add_many\n\ndef test_reg():\n    assert add_many(2, 3) == 5\n")
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE" and req(r, "fails on the original code")["status"] == "incomplete"


def test_te05_baseline_run_does_not_touch_candidate(repo):
    init(repo, "--dod bugfix")
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    from receipts.state import snapshot
    before = snapshot(str(repo))
    run(repo)
    after = snapshot(str(repo))
    assert {k: v for k, v in before.items()} == {k: v for k, v in after.items()}


# TE-06: baseline reconstruction is exact or nothing
def test_te06_unrecoverable_original_is_inconclusive(repo):
    (repo / "helper.py").write_text("X = 1\n")  # untracked, part of the baseline
    init(repo, "--dod bugfix")
    (repo / "helper.py").write_text("X = 2\n")
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    r = run(repo)
    proof = req(r, "fails on the original code")
    assert proof["status"] == "incomplete" and "can't be recovered" in proof["evidence"][0]["detail"]


def test_te06_original_from_checkpoint_store(repo):
    (repo / "helper.py").write_bytes(b"X = 1\n")
    init(repo, "--dod bugfix")
    from receipts import checkpoint as cpm
    from receipts.state import snapshot
    cpm._save_object(str(repo), "helper.py")  # an earlier checkpoint kept the original
    (repo / "helper.py").write_text("X = 2\n")
    base = ct.load_json(ct.paths(str(repo))[2])["files"]
    assert te.baseline_content(str(repo), "helper.py", base["helper.py"]) == b"X = 1\n"


# TE-07: mutation sampling
WEAK = "from calc import add\n\ndef test_reg():\n    assert isinstance(add(2, 3), int)\n"


def test_te07_weak_test_lets_mutants_survive(repo):
    init(repo)
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(WEAK)
    m = run(repo, mutate=5)["mutation"]
    assert m["ran"] and m["tried"] >= 1 and m["caught"] < m["tried"]
    assert m["survived"][0]["file"] == "calc.py"


def test_te07_strong_test_catches_mutants(repo):
    init(repo)
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    r = run(repo, mutate=5)
    assert r["mutation"]["score"] == 1.0
    assert "small bugs planted" in vmod.render({**r, "id": "x"})


def test_te07_mutation_never_changes_candidate_or_outcome(repo):
    init(repo)
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(WEAK)
    from receipts.state import snapshot
    before = snapshot(str(repo))
    r = run(repo, mutate=5)
    assert snapshot(str(repo)) == before and r["outcome"] == "VERIFIED"


def test_te07_only_changed_lines_are_mutated(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n\ndef sub(a, b):\n    return a - b\n")
    sh("git add -A && git -c user.email=a@b -c user.name=a commit -qm two", repo)
    init(repo)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
    (repo / "tests" / "test_reg.py").write_text(REG)
    m = run(repo, mutate=10)["mutation"]
    assert m["ran"] and all(s["line"] == 2 for s in m["survived"])
    base = ct.load_json(ct.paths(str(repo))[2])["files"]
    assert te.changed_lines(str(repo), "calc.py", base) == {2}


def test_te07_skipped_when_tests_fail_or_no_pytest(repo):
    init(repo)
    (repo / "tests" / "test_reg.py").write_text(REG)
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b - 0\n")
    assert "don't pass" in run(repo, mutate=3)["mutation"]["why"]
    relock(repo, lambda c: c["checks"][0].update(run="make test"))
    assert "pytest" in run(repo, mutate=3)["mutation"]["why"]


def test_te07_mutation_score_requirement(repo):
    init(repo)
    relock(repo, lambda c: c.update(requirements=[{"id": "REQ-1", "text": "tests catch bugs", "required": True,
                                                   "evidence": [{"type": "mutation_score", "min": 0.8}]}]))
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(WEAK)
    assert run(repo)["outcome"] == "INCOMPLETE"  # no sample taken
    assert run(repo, mutate=5)["outcome"] == "FAILED"
    (repo / "tests" / "test_reg.py").write_text(REG)
    assert run(repo, mutate=5)["outcome"] == "VERIFIED"


def test_te07_contract_can_request_sampling(repo):
    init(repo)
    relock(repo, lambda c: c.update(mutation={"sample": 3}))
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    assert run(repo)["mutation"]["ran"]


# TE-08: CI mode
def test_te08_ci_mode_findings_and_proof(repo):
    init(repo, "--dod bugfix")
    sh(f"{PY} -m receipts export && git add -A && git -c user.email=a@b -c user.name=a commit -qm c && git branch base", repo)
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    (repo / "tests" / "test_skip.py").write_text("import pytest\n@pytest.mark.skip\ndef test_s():\n    assert 0\n")
    r = run(repo, base="base")
    assert any(f["kind"] == "skip" for f in r["test_findings"])
    assert req(r, "fails on the original code")["status"] == "met"


# TE-09: receipts stay compatible
def test_te09_findings_dont_change_outcome_without_requirements(repo):
    init(repo)
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_new.py").write_text("def test_a():\n    assert True\n")
    r = run(repo)
    assert r["outcome"] == "VERIFIED" and r["test_findings"] and r["mutation"] is None
    assert "Test quality" in vmod.render({**r, "id": "x"})


def test_te09_labels_for_new_evidence():
    from receipts import dod
    assert "original code" in dod._ev_label({"type": "fails_on_baseline"})
    assert "60%" in dod._ev_label({"type": "mutation_score"})
