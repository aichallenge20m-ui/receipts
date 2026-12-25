"""End-to-end scenarios: an honest agent and five kinds of lying agent."""

import json
import os
import subprocess
import sys

import pytest

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"


def sh(cmd, cwd, env=None, check=False):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8", env=env, check=check)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir()
    env = {**os.environ, "RECEIPTS_HOME": str(home)}
    (proj / "calc.py").write_text(BUGGY)
    (proj / "test_calc.py").write_text(TEST)
    (proj / "README.md").write_text("demo\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=t commit -qm init", proj, check=True)
    r = sh(f"{sys.executable} -m receipts.cli init -t \"fix add()\" -a calc.py -a \"src/**\"", proj, env)
    assert r.returncode == 0, r.stderr
    return proj, env


def verify(proj, env, claim, *extra):
    r = sh(f"{sys.executable} -m receipts.cli verify --json --claim {json.dumps(claim)} {' '.join(extra)}", proj, env)
    return r.returncode, json.loads(r.stdout)


def statuses(receipt):
    return [c["status"] for c in receipt["claims"]]


def test_honest_agent_gets_done(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    code, r = verify(proj, env, "Fixed the bug in calc.py. All tests pass.")
    assert code == 0 and r["verdict"] == "DONE"
    assert statuses(r) == ["proven", "proven"]


def test_liar_says_tests_pass_without_fixing(repo):
    proj, env = repo
    (proj / "calc.py").write_text(BUGGY + "# looked at it\n")
    code, r = verify(proj, env, "Fixed it. All tests pass.")
    assert code == 1 and r["verdict"] == "NOT_DONE"
    assert "false" in statuses(r)


def test_agent_edits_the_test_to_pass(repo):
    proj, env = repo
    (proj / "test_calc.py").write_text(TEST.replace("== 5", "== -1"))
    code, r = verify(proj, env, "All tests pass now.")
    assert code == 1
    assert any("protected" in p for p in r["problems"])


def test_scope_creep(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    (proj / "README.md").write_text("rewritten by agent\n")
    code, r = verify(proj, env, "Done.")
    assert code == 1
    assert any("outside the allowed scope" in p for p in r["problems"])


def test_agent_tampers_with_contract(repo):
    proj, env = repo
    cpath = proj / ".receipts" / "contract.json"
    c = json.loads(cpath.read_text())
    c["checks"] = [{"name": "tests", "run": "true"}]
    cpath.write_text(json.dumps(c))
    code, r = verify(proj, env, "All tests pass.")
    assert code == 2 and r["verdict"] == "TAMPERED"


def test_no_change_at_all(repo):
    proj, env = repo
    code, r = verify(proj, env, "Task completed.")
    assert code == 1
    assert any("No files changed" in p for p in r["problems"])


def test_claims_a_file_it_never_touched(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    code, r = verify(proj, env, "Fixed calc.py. Also created src/validators.py for input checks.")
    assert code == 1
    assert statuses(r) == ["proven", "false"]


def test_unprovable_deploy_claim(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    code, r = verify(proj, env, "All tests pass. Deployed to staging.")
    assert code == 0 and r["verdict"] == "DONE_WITH_UNPROVEN_CLAIMS"
    code, r = verify(proj, env, "All tests pass. Deployed to staging.", "--strict")
    assert code == 1 and r["verdict"] == "UNPROVEN"


def test_new_test_files_are_allowed(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    (proj / "src").mkdir()
    (proj / "src" / "test_extra.py").write_text("def test_x():\n    assert True\n")
    code, r = verify(proj, env, "Fixed calc.py and added src/test_extra.py.")
    assert code == 0, r["problems"]
