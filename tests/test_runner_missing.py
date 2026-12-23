"""A check whose test runner isn't installed produced no evidence: INCOMPLETE, not FAILED."""

import os
import subprocess
import sys

from receipts import verify as vmod

PY = sys.executable


def test_python_module_runner_missing_is_not_run(tmp_path):
    r = vmod.run_check({"name": "tests", "run": f"{PY} -m no_such_runner_xyz -q"}, str(tmp_path), 60)
    assert r["ran"] is False and r["why_not_run"] == "test runner not installed (no_such_runner_xyz)"
    assert r["passed"] is False


def test_import_error_inside_tests_is_still_a_failure(tmp_path):
    (tmp_path / "test_a.py").write_text("import no_such_module_in_test\n\ndef test_a():\n    assert True\n")
    r = vmod.run_check({"name": "tests", "run": f"{PY} -m pytest -q -p no:cacheprovider"}, str(tmp_path), 60)
    assert r["ran"] is True and r["passed"] is False


def test_npm_missing_script_is_not_run(tmp_path):
    out = "npm ERR! Missing script: \"test\"\n"
    assert vmod._runner_missing("npm test", 1, out) == "test runner not installed (npm script \"test\")"
    assert vmod._runner_missing("npm test", 1, "1 failing\n") is None


def test_verify_outcome_is_incomplete(tmp_path, monkeypatch):
    proj = tmp_path / "p"
    proj.mkdir()
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "h"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (proj / "a.py").write_text("x = 1\n")
    subprocess.run("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm i",
                   cwd=proj, shell=True, check=True)
    subprocess.run(f'{PY} -m receipts init -t "t" -c "tests={PY} -m no_such_runner_xyz" --no-detect',
                   cwd=proj, shell=True, check=True, capture_output=True)
    (proj / "a.py").write_text("x = 2\n")
    r = vmod.verify(str(proj), sign=False)
    assert r["outcome"] == "INCOMPLETE" and any("test runner not installed" in i for i in r["incomplete"])
