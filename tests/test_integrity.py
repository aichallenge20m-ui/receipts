"""v0.6 Verification Integrity: one test (or more) per requirement INT-01..INT-11."""

import json
import os
import subprocess
import sys
import threading

import pytest

from receipts import integrity, verify as vmod
from receipts.state import snapshot

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
PY = sys.executable


def sh(cmd, cwd, env=None):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8", env=env)


def contract_set(proj, checks):
    """Replace the contract's checks and re-lock it as a person would (approve needs a TTY)."""
    from receipts import contract as ct
    _, cpath, bpath = ct.paths(str(proj))
    c = ct.load_json(cpath)
    c["checks"] = checks
    ct.save_json(cpath, c)
    ct.write_lock(str(proj), ct.canonical_hash(c), ct.canonical_hash(ct.load_json(bpath)))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setenv("RECEIPTS_HOME", str(home))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    (proj / "calc.py").write_text(BUGGY)
    (proj / "test_calc.py").write_text(TEST)
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=t commit -qm init", proj)
    r = sh(f"{PY} -m receipts.cli init -t \"fix add()\" -a calc.py", proj, os.environ.copy())
    assert r.returncode == 0, r.stderr
    return proj


def run(proj, **kw):
    return vmod.verify(str(proj), **kw)

# INT-01 outcome model + legacy mapping


def test_int01_verified_maps_to_done(repo):
    (repo / "calc.py").write_text(FIXED)
    r = run(repo, claim_text="Fixed add(). All tests pass.")
    assert r["outcome"] == "VERIFIED" and r["verdict"] == "DONE" and r["exit"] == 0
    assert r["receipts_version"] == 2


def test_int01_failed_maps_to_not_done(repo):
    (repo / "calc.py").write_text("def add(a, b):\n    return 0\n")
    r = run(repo, claim_text="All tests pass.")
    assert r["outcome"] == "FAILED" and r["verdict"] == "NOT_DONE" and r["exit"] == 1


def test_int01_unverified_in_strict(repo):
    (repo / "calc.py").write_text(FIXED)
    r = run(repo, claim_text="Fixed add(). Deployed to production.", strict=True)
    assert r["outcome"] == "UNVERIFIED" and r["verdict"] == "UNPROVEN" and r["exit"] == 1


def test_int01_blocked_without_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "h"))
    p = tmp_path / "empty"
    p.mkdir()
    r = vmod.verify(str(p))
    assert r["outcome"] == "BLOCKED" and r["exit"] == 2


def test_int01_tampered(repo):
    from receipts import contract as ct
    (repo / "calc.py").write_text(FIXED)
    _, cpath, _ = ct.paths(str(repo))
    c = ct.load_json(cpath)
    c["checks"] = [{"name": "tests", "run": "true"}]
    ct.save_json(cpath, c)  # edited after lock, not re-approved
    r = run(repo)
    assert r["outcome"] == "TAMPERED" and r["exit"] == 2

# INT-02 missing evidence never succeeds


def test_int02_no_checks_is_incomplete_even_with_good_code(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [])
    for strict in (False, True):
        r = run(repo, strict=strict)
        assert r["outcome"] == "INCOMPLETE" and r["exit"] != 0


def test_int02_command_not_found_is_incomplete(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "tests", "run": "definitely-not-a-real-command-xyz"}])
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE" and r["checks"][0]["ran"] is False


def test_int02_timeout_is_incomplete(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "slow", "run": f'{PY} -c "import time; time.sleep(5)"', "timeout": 1}])
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE" and r["checks"][0]["why_not_run"] == "timed out"


def test_int02_missing_hidden_tests_is_incomplete(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "hidden", "run": "pytest {holdout}"}])
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE" and r["exit"] != 0

# INT-03 checks that change the candidate are caught


def test_int03_check_that_edits_candidate_is_incomplete(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "fmt-and-pass", "run": "echo '# touched' >> calc.py"}])
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE"
    assert any("calc.py" in x for x in r["incomplete"])

# INT-04 isolated mode leaves the candidate untouched


def test_int04_isolated_runs_in_copy(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "tests", "run": f"{PY} -m pytest -q"},
                        {"name": "scribble", "run": "echo x >> calc.py"}])
    before = (repo / "calc.py").read_text()
    r = run(repo, isolated=True)
    assert (repo / "calc.py").read_text() == before
    assert r["outcome"] == "VERIFIED" and r["assurance"] == "local+isolated"


def test_int04_isolated_still_catches_failures(repo):
    contract_set(repo, [{"name": "tests", "run": f"{PY} -m pytest -q"}])
    (repo / "calc.py").write_text("def add(a, b):\n    return 1\n")
    assert run(repo, isolated=True)["outcome"] == "FAILED"

# INT-05 stale evidence


def test_int05_receipt_goes_stale_when_files_change(repo):
    (repo / "calc.py").write_text(FIXED)
    r = run(repo)
    assert vmod.is_stale(str(repo), r) is False
    (repo / "calc.py").write_text(FIXED + "\n# later edit\n")
    assert vmod.is_stale(str(repo), r) is True
    out = sh(f"{PY} -m receipts.cli check .receipts/latest.json", repo, os.environ.copy())
    assert out.returncode == 3 and "STALE" in out.stdout


def test_int05_fresh_receipt_checks_clean(repo):
    (repo / "calc.py").write_text(FIXED)
    run(repo)
    out = sh(f"{PY} -m receipts.cli check .receipts/latest.json", repo, os.environ.copy())
    assert out.returncode == 0, out.stdout

# INT-06 concurrent verification


def test_int06_second_verification_is_blocked(repo):
    (repo / "calc.py").write_text(FIXED)
    with integrity.verification_lock(str(repo / ".receipts")):
        r = run(repo)
    assert r["outcome"] == "BLOCKED" and r["exit"] == 2
    assert run(repo)["outcome"] == "VERIFIED"  # lock released


def test_int06_parallel_verifications_one_wins(repo):
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "slow", "run": f'{PY} -c "import time; time.sleep(1.5)"'}])
    results = []
    ts = [threading.Thread(target=lambda: results.append(run(repo)["outcome"])) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == ["BLOCKED", "VERIFIED"]
    json.loads((repo / ".receipts" / "latest.json").read_text())  # evidence intact

# INT-07 crash-safe writes


def test_int07_atomic_write_keeps_old_file_on_failure(tmp_path):
    p = tmp_path / "latest.json"
    integrity.atomic_write_json(str(p), {"ok": 1})

    class Boom:
        pass
    with pytest.raises(TypeError):
        integrity.atomic_write_json(str(p), {"bad": Boom()})
    assert json.loads(p.read_text()) == {"ok": 1}
    assert not [f for f in os.listdir(tmp_path) if f.startswith(".tmp-")]

# INT-08 redaction


def test_int08_redacts_common_secrets():
    c = [0]
    text = ("token ghp_" + "a" * 36 + " key sk-ant-" + "b" * 30 + " AKIA" + "C" * 16 +
            " password=hunter2secret Authorization: Bearer " + "d" * 30)
    out = integrity.redact(text, c)
    for leak in ("ghp_aaaa", "sk-ant-bbbb", "AKIACCCC", "hunter2secret", "dddddddd"):
        assert leak not in out
    assert c[0] >= 5


def test_int08_secret_in_check_output_is_redacted(repo, monkeypatch):
    monkeypatch.setenv("MY_SERVICE_TOKEN", "s3cr3t-value-123456")
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "leaky", "run": f'{PY} -c "import os, sys; print(os.environ[\'MY_SERVICE_TOKEN\']); sys.exit(1)"'}])
    r = run(repo)
    blob = json.dumps(r)
    assert "s3cr3t-value-123456" not in blob and r["redactions"] >= 1
    assert "s3cr3t-value-123456" not in (repo / ".receipts" / "latest.json").read_text()


def test_int08_redaction_leaves_ordinary_text():
    assert integrity.redact("All 12 tests passed in 0.3s") == "All 12 tests passed in 0.3s"

# INT-09 unreadable files


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="permission bits don't stop root / Windows")
def test_int09_unreadable_file_makes_incomplete(repo):
    (repo / "calc.py").write_text(FIXED)
    secret = repo / "notes.txt"
    secret.write_text("x")
    secret.chmod(0)
    try:
        r = run(repo)
        assert r["outcome"] == "INCOMPLETE" and any("notes.txt" in x for x in r["incomplete"])
    finally:
        secret.chmod(0o644)


def test_int09_snapshot_reports_unreadable(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("a")
    from receipts import state
    monkeypatch.setattr(state, "_hash_file", lambda p: None)
    errs = []
    assert state.snapshot(str(tmp_path), errs) == {} and errs == ["a.txt"]

# INT-10 signer identity


def test_int10_key_command_and_pinning(repo, monkeypatch):
    pytest.importorskip("cryptography")
    monkeypatch.delenv("RECEIPTS_SIGNING", raising=False)
    from receipts import signing
    alg, pub = signing.identity()
    assert alg == "ed25519" and len(pub) > 20
    (repo / "calc.py").write_text(FIXED)
    r = run(repo)
    assert signing.check(r, trusted_public_key=pub)[0]
    ok, msg = signing.check(r, trusted_public_key="A" * 44)
    assert not ok and "different key" in msg
    monkeypatch.setenv("RECEIPTS_TRUSTED_KEY", "A" * 44)
    assert not signing.check(r)[0]

# INT-11 assurance level


def test_int11_assurance_recorded(repo):
    (repo / "calc.py").write_text(FIXED)
    assert run(repo)["assurance"] == "local"


def test_tree_hash_changes_with_content(tmp_path):
    (tmp_path / "a").write_text("1")
    h1 = integrity.tree_hash(snapshot(str(tmp_path)))
    (tmp_path / "a").write_text("2")
    assert h1 != integrity.tree_hash(snapshot(str(tmp_path)))


def test_int09_unreadable_file_makes_incomplete_any_user(repo, monkeypatch):
    (repo / "calc.py").write_text(FIXED)
    (repo / "notes.txt").write_text("x")
    from receipts import state
    real = state._hash_file
    monkeypatch.setattr(state, "_hash_file", lambda p: None if p.endswith("notes.txt") else real(p))
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE" and any("notes.txt" in x for x in r["incomplete"])


def test_int03_mutation_beats_failure(repo):
    """If checks changed the candidate, even failing results can't be trusted: INCOMPLETE, not FAILED."""
    (repo / "calc.py").write_text(FIXED)
    contract_set(repo, [{"name": "scribble", "run": "echo x >> calc.py"}, {"name": "fails", "run": "exit 1"}])
    r = run(repo)
    assert r["outcome"] == "INCOMPLETE"
