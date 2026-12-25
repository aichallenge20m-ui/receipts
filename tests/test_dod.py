"""v0.7 Definition of Done engine: one test (or more) per requirement DOD-01..DOD-10."""

import json
import os
import subprocess
import sys

import pytest

from receipts import contract as ct
from receipts import dod
from receipts import verify as vmod

PY = sys.executable
BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = "from calc import add\n\ndef test_zero():\n    assert add(1, 0) == 1\n"
REGRESSION = "from calc import add\n\ndef test_sum():\n    assert add(2, 3) == 5\n"


def sh(cmd, cwd, input_text=None):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8", input=input_text)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (proj / "calc.py").write_text(BUGGY)
    (proj / "tests" / "test_calc.py").write_text(TEST)
    (proj / "pyproject.toml").write_text("[project]\nname='x'\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    monkeypatch.chdir(proj)
    return proj


def init(proj, task, *extra):
    r = sh(f'{PY} -m receipts init -t "{task}" -c "tests={PY} -m pytest -q" --no-detect ' + " ".join(extra), proj)
    assert r.returncode == 0, r.stderr
    return r.stdout


def verify(proj, **kw):
    return vmod.verify(str(proj), sign=False, **kw)


def reqs(r):
    return {q["id"]: q for q in r["requirements"]}


def relock(proj, contract):
    _, cpath, bpath = ct.paths(str(proj))
    ct.save_json(cpath, contract)
    ct.write_lock(str(proj), ct.canonical_hash(contract), ct.canonical_hash(ct.load_json(bpath)), contract=contract)


# DOD-01: deterministic task classification
@pytest.mark.parametrize("task,expected", [
    ("Fix add() returning the wrong sum", "bugfix"),
    ("App crashes when the list is empty", "bugfix"),
    ("Add CSV export to the report page", "feature"),
    ("Refactor the payment module", "refactor"),
    ("Rename helpers in utils", "refactor"),
    ("Fix typos in the README", "docs"),
    ("Bump requests to 2.32", "dependency"),
    ("Upgrade dependencies", "dependency"),
    ("Upgrade django to 5.1", "dependency"),
    ("Add a dependency check page", "feature"),
    ("Patch the XSS vulnerability in comments", "security"),
    ("Add OAuth login", "auth"),
    ("Reset password flow", "auth"),
])
def test_dod01_classify(task, expected):
    assert dod.classify(task)[0] == expected


def test_dod01_classify_is_stable_and_none_when_unknown():
    assert dod.classify("Quarterly thoughts") == (None, None)
    assert dod.classify("Fix the bug") == dod.classify("Fix the bug")


# DOD-02: project-aware detection
def test_dod02_detects_languages(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "go.mod").write_text("module x\n")
    p = dod.detect_project(str(tmp_path))
    assert p["languages"] == ["javascript", "go"]
    assert "*_test.go" in p["test_globs"] and "*.spec.ts" in p["test_globs"]
    assert "go.sum" in p["manifest_globs"] and "package-lock.json" in p["manifest_globs"]


def test_dod02_unknown_project_has_generic_test_globs(tmp_path):
    p = dod.detect_project(str(tmp_path))
    assert p["languages"] == [] and "tests/**" in p["test_globs"]


# DOD-03: numbered requirements, every template builds
@pytest.mark.parametrize("name", dod.TEMPLATES)
def test_dod03_templates_have_sequential_ids_and_valid_evidence(tmp_path, name):
    (tmp_path / "pyproject.toml").write_text("")
    rs, info = dod.build("x", str(tmp_path), ["tests"], template_name=name)
    assert info["template"] == name
    assert [r["id"] for r in rs] == [f"REQ-{i}" for i in range(1, len(rs) + 1)]
    for r in rs:
        assert r["evidence"] and all(e["type"] in dod.EVIDENCE_TYPES + ("protected",) for e in r["evidence"])


def test_dod03_unknown_template_rejected(repo):
    r = sh(f'{PY} -m receipts init -t "x" --dod nonsense', repo)
    assert r.returncode == 2 and "unknown template" in r.stderr


def test_dod03_preview_locks_nothing(repo):
    r = sh(f'{PY} -m receipts dod -t "Fix the crash" --json', repo)
    data = json.loads(r.stdout)
    assert data["template"] == "bugfix" and data["requirements"][0]["id"] == "REQ-1"
    assert not (repo / ".receipts").exists()


def test_dod03_extra_requirements_are_manual(repo):
    init(repo, "Fix add", "--dod bugfix", '--require "Works on mobile"')
    c = ct.load_json(ct.paths(str(repo))[1])
    last = c["requirements"][-1]
    assert last["id"] == "REQ-5" and last["evidence"] == [{"type": "manual"}]


def test_dod03_without_dod_flag_contract_is_unchanged(repo):
    init(repo, "Fix add")
    c = ct.load_json(ct.paths(str(repo))[1])
    assert "requirements" not in c


# DOD-04: per-requirement evidence in the receipt; bugfix needs a regression test
def test_dod04_bugfix_without_regression_test_fails(repo):
    init(repo, "Fix add", "--dod auto")
    (repo / "calc.py").write_text(FIXED)
    r = verify(repo)
    assert r["outcome"] == "FAILED"
    assert reqs(r)["REQ-1"]["status"] == "unmet" and reqs(r)["REQ-3"]["status"] == "met"
    assert any("REQ-1" in f for f in r["fixes_for_agent"])


def test_dod04_bugfix_with_regression_test_verified(repo):
    init(repo, "Fix add", "--dod auto")
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_regression.py").write_text(REGRESSION)
    r = verify(repo)
    assert r["outcome"] == "VERIFIED", r["problems"]
    assert all(q["status"] == "met" for q in r["requirements"])
    assert "Definition of done (4/4 met)" in vmod.render({**r, "id": "x"})


def test_dod04_editing_existing_test_fails_requirement(repo):
    init(repo, "Fix add", "--dod bugfix")
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_regression.py").write_text(REGRESSION)
    (repo / "tests" / "test_calc.py").write_text("def test_zero():\n    assert True\n")
    r = verify(repo)
    assert r["outcome"] == "FAILED" and reqs(r)["REQ-4"]["status"] == "unmet"


def test_dod04_refactor_must_not_touch_tests(repo):
    init(repo, "Refactor calc", "--dod auto")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b  # tidy\n")
    (repo / "tests" / "test_new.py").write_text(REGRESSION)
    r = verify(repo)
    assert reqs(r)["REQ-1"]["status"] == "unmet"


def test_dod04_docs_only_changed(repo):
    init(repo, "Update the docs", "--dod docs")
    (repo / "README.md").write_text("# hi\n")
    assert reqs(verify(repo))["REQ-1"]["status"] == "met"
    (repo / "calc.py").write_text(FIXED)
    r = verify(repo)
    assert reqs(r)["REQ-1"]["status"] == "unmet" and "calc.py" in r["requirements"][0]["evidence"][0]["detail"]


def test_dod04_secrets_requirement(repo):
    init(repo, "Add OAuth login", "--dod auto")
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_login.py").write_text(REGRESSION)
    (repo / "auth.py").write_text('TOKEN = "ghp_' + "a" * 36 + '"\n')
    r = verify(repo)
    secret = [q for q in r["requirements"] if "secrets" in q["text"]][0]
    assert secret["status"] == "unmet" and "auth.py" in secret["evidence"][0]["detail"]
    assert "ghp_" not in json.dumps(r)  # the receipt itself stays redacted


# DOD-05: manual requirements never count as proven
def test_dod05_manual_requirement_is_not_proven(repo):
    init(repo, "Fix add", "--dod bugfix", '--require "Reviewed by security"')
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_regression.py").write_text(REGRESSION)
    r = verify(repo)
    assert r["outcome"] == "VERIFIED" and r["verdict"] == "DONE_WITH_UNPROVEN_CLAIMS"
    assert reqs(r)["REQ-5"]["status"] == "manual"
    strict = verify(repo, strict=True)
    assert strict["outcome"] == "UNVERIFIED" and strict["exit"] == 1


# DOD-06: advisory requirements are reported but never change the outcome
def test_dod06_advisory_requirement(repo):
    init(repo, "Add a subtract function", "--dod feature")
    (repo / "calc.py").write_text(BUGGY + "\ndef sub(a, b):\n    return a - b\n")
    (repo / "tests" / "test_sub.py").write_text("from calc import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n")
    r = verify(repo)
    docs = reqs(r)["REQ-4"]
    assert docs["required"] is False and docs["status"] == "unmet"
    assert r["outcome"] == "VERIFIED"


# DOD-07: evidence that can't be produced is INCOMPLETE, not success
def test_dod07_requirement_on_missing_check_is_incomplete(repo):
    init(repo, "Fix add", "--dod bugfix")
    c = ct.load_json(ct.paths(str(repo))[1])
    c["requirements"].append({"id": "REQ-9", "text": "Lint passes", "required": True,
                              "evidence": [{"type": "check", "name": "lint"}]})
    relock(repo, c)
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_regression.py").write_text(REGRESSION)
    r = verify(repo)
    assert r["outcome"] == "INCOMPLETE" and reqs(r)["REQ-9"]["status"] == "incomplete"


def test_dod07_present_and_absent_patterns(repo):
    init(repo, "Fix add", "--dod bugfix")
    c = ct.load_json(ct.paths(str(repo))[1])
    c["requirements"] += [
        {"id": "REQ-4", "text": "uses +", "required": True,
         "evidence": [{"type": "present", "pattern": r"a \+ b", "paths": ["calc.py"]}]},
        {"id": "REQ-5", "text": "no print", "required": True, "evidence": [{"type": "absent", "pattern": r"print\("}]},
    ]
    relock(repo, c)
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_regression.py").write_text(REGRESSION)
    assert verify(repo)["outcome"] == "VERIFIED"
    (repo / "calc.py").write_text(FIXED + "print('debug')\n")
    assert reqs(verify(repo))["REQ-5"]["status"] == "unmet"


# DOD-08: requirements are locked; changing them without re-approval is tampering
def test_dod08_editing_requirements_is_tampering(repo):
    init(repo, "Fix add", "--dod bugfix")
    cpath = ct.paths(str(repo))[1]
    c = ct.load_json(cpath)
    c["requirements"] = c["requirements"][1:]
    ct.save_json(cpath, c)
    assert verify(repo)["outcome"] == "TAMPERED"


# DOD-09: anti-weakening detection
def _base():
    return {"checks": [{"name": "tests", "run": "pytest"}],
            "scope": {"allowed": ["src/**"], "protected": ["tests/**"]}, "require_change": True,
            "requirements": [{"id": "REQ-1", "text": "regression test", "required": True,
                              "evidence": [{"type": "added", "paths": ["tests/**"]}]},
                             {"id": "REQ-2", "text": "docs", "required": True,
                              "evidence": [{"type": "changed", "paths": ["docs/**"]}]}]}


def test_dod09_same_or_stronger_is_not_weaker():
    old = _base()
    new = json.loads(json.dumps(old))
    new["requirements"].append({"id": "REQ-3", "text": "more", "required": True, "evidence": [{"type": "manual"}]})
    new["checks"].append({"name": "lint", "run": "ruff"})
    assert dod.weakening(old, old) == [] and dod.weakening(old, new) == []
    assert dod.weakening(None, new) == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda c: c["requirements"].pop(0), "REQ-1 was removed"),
    (lambda c: c["requirements"][0].update(required=False), "REQ-1 was made optional"),
    (lambda c: c["requirements"][0].update(text="a test"), "REQ-1 was reworded"),
    (lambda c: c["requirements"][1].update(evidence=[{"type": "manual"}]), "REQ-2 lost evidence"),
    (lambda c: c["checks"].clear(), "check 'tests' was removed"),
    (lambda c: c["checks"][0].update(run="true"), "command changed"),
    (lambda c: c["scope"]["allowed"].append("**"), "scope widened"),
    (lambda c: c["scope"]["protected"].clear(), "protection removed"),
    (lambda c: c.update(require_change=False), "no longer requires a file change"),
])
def test_dod09_weakening_detected(mutate, needle):
    old = _base()
    new = json.loads(json.dumps(old))
    mutate(new)
    found = dod.weakening(old, new)
    assert any(needle in w for w in found), found


def test_dod09_lock_keeps_approved_contract(repo):
    init(repo, "Fix add", "--dod bugfix")
    lock = ct.read_lock(str(repo))
    assert lock["contract"]["requirements"][0]["id"] == "REQ-1"


def test_dod09_ci_reports_weakened_branch_contract(repo):
    init(repo, "Fix add", "--dod bugfix")
    sh(f"{PY} -m receipts export", repo)
    sh("git add receipts.contract.json && git -c user.email=a@b -c user.name=a commit -qm contract", repo)
    sh("git branch base", repo)
    c = json.loads((repo / "receipts.contract.json").read_text())
    c["requirements"] = c["requirements"][1:]
    (repo / "receipts.contract.json").write_text(json.dumps(c))
    (repo / "calc.py").write_text(FIXED)
    r = verify(repo, base="base")
    assert any("asks for less" in p and "REQ-1 was removed" in p for p in r["problems"])
    assert r["outcome"] == "FAILED"


# DOD-10: receipts stay compatible
def test_dod10_receipt_without_dod_has_empty_requirements(repo):
    init(repo, "Fix add")
    (repo / "calc.py").write_text(FIXED)
    r = verify(repo)
    assert r["outcome"] == "VERIFIED" and r["requirements"] == [] and r["verdict"] == "DONE"


def test_dod04_editing_an_existing_test_is_not_a_new_regression_test(repo):
    init(repo, "Fix add", "--dod bugfix")
    (repo / "calc.py").write_text(FIXED)
    (repo / "tests" / "test_calc.py").write_text(TEST + REGRESSION.replace("from calc import add\n\n", ""))
    r = verify(repo)
    assert reqs(r)["REQ-1"]["status"] == "unmet"
