"""v0.8 Smart Verify: tests per requirement SV-01..SV-10."""

import json
import os
import subprocess
import sys

import pytest

from receipts import contract as ct
from receipts import smart
from receipts import verify as vmod

PY = sys.executable
CALC_BAD = "def add(a, b):\n    return a - b\n"
CALC_OK = "def add(a, b):\n    return a + b\n"
STR_OK = "def shout(s):\n    return s.upper()\n"


def sh(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (proj / "calc.py").write_text(CALC_BAD)
    (proj / "strs.py").write_text(STR_OK)
    (proj / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (proj / "tests" / "test_strs.py").write_text("from strs import shout\n\ndef test_shout():\n    assert shout('a') == 'A'\n")
    (proj / "README.md").write_text("# x\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    monkeypatch.chdir(proj)
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect', proj)
    assert r.returncode == 0, r.stderr
    return proj


def run(proj, **kw):
    kw.setdefault("smart", True)
    return vmod.verify(str(proj), sign=False, **kw)


def relock(proj, mutate):
    _, cpath, bpath = ct.paths(str(proj))
    c = ct.load_json(cpath)
    mutate(c)
    ct.save_json(cpath, c)
    ct.write_lock(str(proj), ct.canonical_hash(c), ct.canonical_hash(ct.load_json(bpath)), contract=c)


# SV-01: identical inputs reuse a pass; any input change re-runs
def test_sv01_identical_inputs_reuse_pass(repo):
    (repo / "calc.py").write_text(CALC_OK)
    first = run(repo)
    assert first["outcome"] == "VERIFIED" and not first["checks"][0].get("reused")
    second = run(repo)
    assert second["outcome"] == "VERIFIED"
    assert second["checks"][0]["reused"] and second["smart"]["reused"] == ["tests"]
    assert second["evidence"] == "partly reused"


def test_sv01_changed_input_reruns_and_catches_regression(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    (repo / "calc.py").write_text(CALC_BAD)
    r = run(repo)
    assert r["outcome"] == "FAILED" and not r["checks"][0].get("reused")


def test_sv01_changed_command_or_env_reruns(repo, monkeypatch):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    monkeypatch.setenv("CI", "1")
    assert not run(repo)["checks"][0].get("reused")
    relock(repo, lambda c: c["checks"][0].update(run=c["checks"][0]["run"] + " -p no:cacheprovider"))
    assert not run(repo)["checks"][0].get("reused")


def test_sv01_key_covers_toolchain_and_holdout(repo):
    snap = {"calc.py": "a"}
    c = {"name": "t", "run": "python3 -m pytest {holdout}"}
    k1, _ = smart.check_key(str(repo), c, snap, 600)
    hd = ct.holdout_dir(str(repo))
    os.makedirs(hd)
    with open(os.path.join(hd, "test_h.py"), "w") as fh:
        fh.write("def test(): pass\n")
    k2, _ = smart.check_key(str(repo), c, snap, 600)
    assert k1 != k2
    assert smart.check_key(str(repo), c, {"calc.py": "b"}, 600)[0] != k2


# SV-02: store lives outside the repo and is tamper-evident
def test_sv02_store_outside_repo(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    d = smart.cache_dir(str(repo))
    assert os.listdir(d) and not d.startswith(str(repo))


def test_sv02_forged_entry_is_ignored(repo):
    # A forged "pass" for the buggy code must never be replayed.
    c = ct.load_json(ct.paths(str(repo))[1])["checks"][0]
    from receipts.state import snapshot
    (repo / "calc.py").write_text(CALC_BAD + "# touched\n")
    key, _ = smart.check_key(str(repo), c, snapshot(str(repo)), 600)
    os.makedirs(smart.cache_dir(str(repo)), exist_ok=True)
    forged = {"key": key, "stored_at": "now", "receipt": "", "mac": "0" * 64,
              "result": {"name": "tests", "run": c["run"], "exit_code": 0, "passed": True, "seconds": 9, "ran": True,
                         "output_tail": ""}}
    with open(os.path.join(smart.cache_dir(str(repo)), key + ".json"), "w") as fh:
        json.dump(forged, fh)
    r = run(repo)
    assert r["outcome"] == "FAILED" and not r["checks"][0].get("reused")
    assert any("integrity check" in n for n in r["smart"]["notes"])


def test_sv02_edited_entry_is_ignored(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    d = smart.cache_dir(str(repo))
    p = os.path.join(d, os.listdir(d)[0])
    e = json.load(open(p))
    e["result"]["seconds"] = 999
    json.dump(e, open(p, "w"))
    assert not run(repo)["checks"][0].get("reused")


# SV-03: only clean passes are stored
def test_sv03_failures_not_stored(repo):
    run(repo)
    assert not os.path.isdir(smart.cache_dir(str(repo))) or not os.listdir(smart.cache_dir(str(repo)))


def test_sv03_not_stored_when_check_mutates_candidate(repo):
    (repo / "calc.py").write_text(CALC_OK)
    relock(repo, lambda c: c["checks"].append({"name": "writer", "run": "echo x >> README.md"}))
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE"
    assert not os.path.isdir(smart.cache_dir(str(repo))) or not os.listdir(smart.cache_dir(str(repo)))


def test_sv03_tampered_contract_never_reuses(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    cpath = ct.paths(str(repo))[1]
    c = ct.load_json(cpath)
    c["task"] = "something else"
    ct.save_json(cpath, c)
    r = run(repo)
    assert r["outcome"] == "TAMPERED" and not r["checks"][0].get("reused")


# SV-04: per-check inputs narrow the key
def test_sv04_inputs_skip_rerun_on_unrelated_change(repo):
    relock(repo, lambda c: c["checks"][0].update(inputs=["**/*.py"]))
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    (repo / "README.md").write_text("# changed docs\n")
    assert run(repo)["checks"][0].get("reused")
    (repo / "strs.py").write_text(STR_OK + "\n")
    assert not run(repo)["checks"][0].get("reused")


def test_sv04_default_key_is_whole_tree(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    (repo / "README.md").write_text("# changed docs\n")
    assert not run(repo)["checks"][0].get("reused")


# SV-05: the receipt says what was reused
def test_sv05_render_marks_reuse(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    r = run(repo)
    text = vmod.render(r)
    assert "♻️ reused" in text and r["checks"][0]["seconds"] == 0.0
    assert r["checks"][0]["reused"]["original_seconds"] > 0


# SV-06: fail fast on affected tests, full suite before VERIFIED
def test_sv06_fail_fast_runs_only_affected_tests(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return 0\n")
    r = run(repo)
    c = r["checks"][0]
    assert r["outcome"] == "FAILED" and c["mode"] == "affected-only"
    assert c["selected"] == ["tests/test_calc.py"] and c["run"].endswith("pytest -q")
    assert "full suite skipped" in vmod.render(r)


def test_sv06_passing_subset_still_runs_full_suite(repo):
    # An unrelated test is already broken at the baseline; the change only touches calc.py.
    (repo / "tests" / "test_strs.py").write_text("def test_other_breaks():\n    assert False\n")
    sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect --force', repo)
    (repo / "calc.py").write_text(CALC_OK)
    r = run(repo)
    assert r["outcome"] == "FAILED" and not r["checks"][0].get("mode")  # subset passed; full run caught it
    assert "test_other_breaks" in r["checks"][0]["output_tail"]


def test_sv06_can_fail_fast_only_plain_pytest():
    assert smart.can_fail_fast("python3 -m pytest -q")
    assert smart.can_fail_fast("pytest -q --tb=short")
    assert not smart.can_fail_fast("pytest tests/unit")
    assert not smart.can_fail_fast("pytest -k fast")
    assert not smart.can_fail_fast("pytest -q && echo ok")
    assert not smart.can_fail_fast("npm test")
    assert not smart.can_fail_fast("python3 -m pytest -q {holdout}")


# SV-07: impact analysis is conservative
def test_sv07_transitive_imports(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "core.py").write_text("X = 1\n")
    (tmp_path / "pkg" / "api.py").write_text("from .core import X\n")
    (tmp_path / "test_api.py").write_text("from pkg.api import X\n")
    (tmp_path / "test_other.py").write_text("import json\n")
    files = ["pkg/__init__.py", "pkg/core.py", "pkg/api.py", "test_api.py", "test_other.py"]
    tests, why = smart.affected_tests(str(tmp_path), files, ["pkg/core.py"])
    assert tests == ["test_api.py"] and why is None


@pytest.mark.parametrize("changed,reason", [
    (["README.md"], "not a Python file"),
    (["conftest.py"], "conftest.py changed"),
    (["gone.py"], "was deleted"),
    ([], "nothing changed"),
])
def test_sv07_unknown_impact_skips_nothing(tmp_path, changed, reason):
    (tmp_path / "conftest.py").write_text("")
    files = ["conftest.py", "README.md"]
    tests, why = smart.affected_tests(str(tmp_path), files, changed)
    assert tests is None and reason in why


def test_sv07_unparseable_file_skips_nothing(tmp_path):
    (tmp_path / "a.py").write_text("def (:\n")
    (tmp_path / "test_a.py").write_text("import a\n")
    tests, why = smart.affected_tests(str(tmp_path), ["a.py", "test_a.py"], ["test_a.py"])
    assert tests is None and "could not be parsed" in why


def test_sv07_non_python_change_runs_full_suite(repo):
    relock(repo, lambda c: c["scope"].update(protected=[]))
    (repo / "README.md").write_text("changed\n")
    r = run(repo)
    assert r["outcome"] == "FAILED" and not r["checks"][0].get("mode")
    assert any("not a Python file" in n for n in r["smart"]["notes"])


# SV-08: off by default; contract switch; CI disables reuse
def test_sv08_off_by_default(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo, smart=False)
    r = run(repo, smart=False)
    assert r["smart"] is None and not r["checks"][0].get("reused") and r["evidence"] == "fresh"


def test_sv08_contract_switch(repo):
    relock(repo, lambda c: c.update(smart=True))
    (repo / "calc.py").write_text(CALC_OK)
    run(repo, smart=False)
    assert run(repo, smart=False)["checks"][0].get("reused")


def test_sv08_init_flag(repo):
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect --smart --force', repo)
    assert r.returncode == 0 and ct.load_json(ct.paths(str(repo))[1])["smart"] is True


def test_sv08_ci_mode_never_reuses(repo):
    sh(f"{PY} -m receipts export && git add -A && git -c user.email=a@b -c user.name=a commit -qm c && git branch base", repo)
    (repo / "calc.py").write_text(CALC_OK)
    run(repo, base="base")
    r = run(repo, base="base")
    assert not r["checks"][0].get("reused") and "reuse is off in CI" in r["smart"]["notes"][0]


# SV-09: clearing the store
def test_sv09_cache_clear(repo):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    out = sh(f"{PY} -m receipts cache clear", repo)
    assert out.returncode == 0 and "Cleared 1" in out.stdout
    assert not run(repo)["checks"][0].get("reused")


def test_sv03_signed_failure_entry_is_never_replayed(repo):
    c = ct.load_json(ct.paths(str(repo))[1])["checks"][0]
    from receipts.state import snapshot
    key, _ = smart.check_key(str(repo), c, snapshot(str(repo)), 600)
    body = {"key": key, "stored_at": "now", "receipt": "",
            "result": {"name": "tests", "run": c["run"], "exit_code": 1, "passed": False, "seconds": 1,
                       "ran": True, "output_tail": ""}}
    os.makedirs(smart.cache_dir(str(repo)), exist_ok=True)
    with open(os.path.join(smart.cache_dir(str(repo)), key + ".json"), "w") as fh:
        json.dump(dict(body, mac=smart._mac(body)), fh)
    entry, note = smart.lookup(str(repo), key)
    assert entry is None and "not a pass" in note


def test_sv01_toolchain_change_reruns(repo, monkeypatch):
    (repo / "calc.py").write_text(CALC_OK)
    run(repo)
    real = smart._toolchain
    monkeypatch.setattr(smart, "_toolchain", lambda cmd: dict(real(cmd), python="9.9.9 (upgraded)"))
    assert not run(repo)["checks"][0].get("reused")


def test_sv07_no_fail_fast_when_most_tests_are_affected(tmp_path):
    # Measured on the Receipts repo: a change affecting 9 of 14 test files made a passing smart run
    # 70% slower (subset, then the full suite). More than half affected: run the full suite directly.
    (tmp_path / "core.py").write_text("X = 1\n")
    files = ["core.py"]
    for i in range(4):
        (tmp_path / f"test_{i}.py").write_text("import core\n" if i < 3 else "import json\n")
        files.append(f"test_{i}.py")
    tests, why = smart.affected_tests(str(tmp_path), files, ["core.py"])
    assert tests is None and "affects 3 of 4 test files" in why
    (tmp_path / "test_2.py").write_text("import json\n")  # exactly half: fail-fast still worth it
    tests, why = smart.affected_tests(str(tmp_path), files, ["core.py"])
    assert tests == ["test_0.py", "test_1.py"] and why is None
