"""v0.9 Checkpoints and recovery: tests per requirement CP-01..CP-12."""

import json
import os
import subprocess
import sys

import pytest

from receipts import checkpoint as cpm
from receipts import contract as ct
from receipts import signing
from receipts import verify as vmod

PY = sys.executable
BAD = "def add(a, b):\n    return a - b\n"
GOOD = "def add(a, b):\n    return a + b\n"
WORSE = "def add(a, b):\n    return 42\n"
REG = "from calc import add\n\ndef test_reg():\n    assert add(1, 1) == 2\n"


def sh(cmd, cwd, input_text=None):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8", input=input_text)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")  # same-size edits in the same second fool .pyc caching
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (proj / "calc.py").write_text(BAD)
    (proj / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (proj / ".gitignore").write_text("local.env\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    monkeypatch.chdir(proj)
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect --dod bugfix', proj)
    assert r.returncode == 0, r.stderr
    return proj


def verified_state(proj):
    (proj / "calc.py").write_text(GOOD)
    (proj / "tests" / "test_reg.py").write_text(REG)
    r = vmod.verify(str(proj))
    assert r["outcome"] == "VERIFIED", r["problems"]
    return r


def get(proj, cid):
    return cpm.get(str(proj), cid)


# CP-01: a checkpoint is "verified" only if a receipt matches its exact files
def test_cp01_unverified_without_matching_receipt(repo):
    (repo / "calc.py").write_text(GOOD)
    cp = cpm.create(str(repo), note="wip")
    assert cp["verified"] is False and cp["receipt"] is None
    assert cp["changes"]["modified"] == ["calc.py"]


def test_cp01_verified_when_receipt_matches(repo):
    r = verified_state(repo)
    cp = cpm.create(str(repo))
    assert cp["verified"] and cp["receipt"]["id"] == r["id"]


def test_cp01_stale_receipt_does_not_make_it_verified(repo):
    verified_state(repo)
    (repo / "calc.py").write_text(WORSE)
    assert cpm.create(str(repo))["verified"] is False


# CP-02: VERIFIED receipts save a checkpoint automatically; others don't
def test_cp02_auto_checkpoint_on_verified_only(repo):
    vmod.verify(str(repo))  # FAILED
    assert cpm.list_all(str(repo)) == []
    verified_state(repo)
    cps = cpm.list_all(str(repo))
    assert len(cps) == 1 and cps[0]["kind"] == "verified" and cps[0]["verified"]


def test_cp02_no_auto_checkpoint_without_signing(repo):
    (repo / "calc.py").write_text(GOOD)
    (repo / "tests" / "test_reg.py").write_text(REG)
    assert vmod.verify(str(repo), sign=False)["outcome"] == "VERIFIED"
    assert cpm.list_all(str(repo)) == []


# CP-03: signed and stored outside the repo; forged checkpoints are not trusted
def test_cp03_outside_repo_and_signed(repo):
    cp = cpm.create(str(repo))
    assert not cpm.store_dir(str(repo)).startswith(str(repo)) and cp["signature"]
    assert get(repo, cp["id"])["_valid"]


def test_cp03_forged_verified_flag_is_rejected(repo):
    (repo / "calc.py").write_text(WORSE)
    cp = cpm.create(str(repo))
    path = os.path.join(cpm.store_dir(str(repo)), cp["id"] + ".json")
    data = json.load(open(path))
    data["verified"] = True
    json.dump(data, open(path, "w"))
    forged = get(repo, cp["id"])
    assert not forged["_valid"]
    assert get(repo, "verified") is None
    assert "not valid" in cpm.resume_brief(str(repo), forged)
    with pytest.raises(cpm.RestoreError, match="signature"):
        cpm.plan_restore(str(repo), forged)


# CP-04: restore writes exact content and removes files added later, leaving ignored files alone
def test_cp04_restore_exact_state(repo):
    verified_state(repo)
    good = get(repo, "verified")
    (repo / "calc.py").write_text(WORSE)
    (repo / "extra.py").write_text("x = 1\n")
    (repo / "local.env").write_text("SECRET=1\n")  # git-ignored: not part of the task
    backup, writes, deletes = cpm.restore(str(repo), good)
    assert (repo / "calc.py").read_text() == GOOD
    assert not (repo / "extra.py").exists() and (repo / "local.env").exists()
    assert sorted(writes) == ["calc.py"] and deletes == ["extra.py"]
    assert vmod.verify(str(repo))["outcome"] == "VERIFIED"


def test_cp04_restore_recreates_deleted_file(repo):
    verified_state(repo)
    good = get(repo, "verified")
    (repo / "tests" / "test_reg.py").unlink()
    cpm.restore(str(repo), good)
    assert (repo / "tests" / "test_reg.py").read_text() == REG


# CP-05: a restore can be undone
def test_cp05_undo_round_trip(repo):
    verified_state(repo)
    good = get(repo, "verified")
    (repo / "calc.py").write_text(WORSE)
    (repo / "extra.py").write_text("x = 1\n")
    backup, _, _ = cpm.restore(str(repo), good)
    assert backup["kind"] == "before-restore"
    cpm.restore(str(repo), get(repo, backup["id"]))
    assert (repo / "calc.py").read_text() == WORSE and (repo / "extra.py").read_text() == "x = 1\n"


def test_cp05_noop_restore_changes_nothing(repo):
    cp = cpm.create(str(repo))
    backup, writes, deletes = cpm.restore(str(repo), get(repo, cp["id"]))
    assert backup is None and not writes and not deletes


# CP-06: refuses when the contract changed
def test_cp06_contract_changed(repo):
    cp = cpm.create(str(repo))
    sh(f'{PY} -m receipts init -t "Another task" -c "tests={PY} -m pytest -q" --no-detect --force', repo)
    with pytest.raises(cpm.RestoreError, match="contract changed"):
        cpm.plan_restore(str(repo), get(repo, cp["id"]))


# CP-07: never writes anything unless every byte can be recovered exactly
def test_cp07_unrecoverable_content_aborts_whole_restore(repo):
    (repo / "calc.py").write_text(GOOD)
    (repo / "new.py").write_text("y = 2\n")
    cp = cpm.create(str(repo))
    import shutil
    shutil.rmtree(os.path.join(cpm.store_dir(str(repo)), "objects"))
    (repo / "calc.py").write_text(WORSE)
    (repo / "new.py").write_text("changed\n")
    with pytest.raises(cpm.RestoreError, match="byte-for-byte"):
        cpm.restore(str(repo), get(repo, cp["id"]))
    assert (repo / "calc.py").read_text() == WORSE and (repo / "new.py").read_text() == "changed\n"


def test_cp07_corrupted_object_is_not_used(repo):
    (repo / "new.py").write_text("y = 2\n")
    cp = cpm.create(str(repo))
    digest = cp["files"]["new.py"]
    with open(cpm._obj_path(str(repo), digest), "wb") as fh:
        fh.write(b"tampered\n")
    (repo / "new.py").write_text("other\n")
    with pytest.raises(cpm.RestoreError):
        cpm.restore(str(repo), get(repo, cp["id"]))


# CP-08: original content comes from git when it isn't in the store
def test_cp08_baseline_content_from_git(repo):
    cp = cpm.create(str(repo))  # nothing changed: no objects stored
    (repo / "calc.py").write_text(WORSE)
    cpm.restore(str(repo), get(repo, cp["id"]))
    assert (repo / "calc.py").read_text() == BAD


# CP-09: the resume brief is factual
def test_cp09_resume_brief_lists_done_and_left(repo):
    (repo / "calc.py").write_text(GOOD)
    vmod.verify(str(repo))  # FAILED: REQ-1 (no regression test) unmet
    cp = cpm.create(str(repo), note="half way")
    text = cpm.resume_brief(str(repo), get(repo, cp["id"]))
    assert "- [ ] REQ-1" in text and "- [x] REQ-3" in text  # v0.10: REQ-2 is "fails on the original code"
    assert "What still needs fixing" in text and "half way" in text
    assert "Files are exactly as at the checkpoint." in text
    (repo / "calc.py").write_text(WORSE)
    assert "Files changed since the checkpoint (1): calc.py" in cpm.resume_brief(str(repo), get(repo, cp["id"]))


def test_cp09_unverified_brief_says_so(repo):
    (repo / "calc.py").write_text(GOOD)
    cp = cpm.create(str(repo))
    assert "Not verified at the checkpoint" in cpm.resume_brief(str(repo), get(repo, cp["id"]))


def test_cp09_brief_warns_when_contract_changed(repo):
    cp = cpm.create(str(repo))
    sh(f'{PY} -m receipts init -t "Another task" -c "tests={PY} -m pytest -q" --no-detect --force', repo)
    assert "contract changed" in cpm.resume_brief(str(repo), get(repo, cp["id"]))


# CP-10: command line
def test_cp10_cli_flow(repo):
    out = sh(f"{PY} -m receipts checkpoint -m first", repo)
    assert out.returncode == 0 and "not verified" in out.stdout
    cid = out.stdout.split()[1]
    (repo / "calc.py").write_text(WORSE)
    dry = sh(f"{PY} -m receipts restore {cid} --dry-run", repo)
    assert dry.returncode == 0 and "dry run" in dry.stdout
    assert "write  calc.py" in dry.stdout and (repo / "calc.py").read_text() == WORSE
    no_tty = sh(f"{PY} -m receipts restore {cid}", repo)
    assert no_tty.returncode == 2 and (repo / "calc.py").read_text() == WORSE
    ok = sh(f"{PY} -m receipts restore {cid} --yes", repo)
    assert ok.returncode == 0 and (repo / "calc.py").read_text() == BAD
    listing = sh(f"{PY} -m receipts checkpoints", repo).stdout
    assert cid in listing and "before-restore" in listing
    brief = sh(f"{PY} -m receipts resume {cid} --out brief.md", repo)
    assert brief.returncode == 0 and (repo / "brief.md").read_text().startswith("# Resume: Fix add")


def test_cp10_no_checkpoints_and_unknown_id(repo):
    assert "No checkpoints yet" in sh(f"{PY} -m receipts checkpoints", repo).stdout
    assert sh(f"{PY} -m receipts resume", repo).returncode == 2
    assert sh(f"{PY} -m receipts restore nope --yes", repo).returncode == 2


def test_cp10_latest_is_newest(repo):
    made = []
    for i in range(6):
        (repo / "calc.py").write_text(BAD + f"# {i}\n")
        made.append(cpm.create(str(repo), note=str(i))["id"])
    assert [c["id"] for c in cpm.list_all(str(repo))] == made
    assert get(repo, "latest")["id"] == made[-1]


# CP-11: notes are redacted
def test_cp11_note_redacted(repo):
    cp = cpm.create(str(repo), note="token ghp_" + "a" * 36)
    assert "ghp_" not in json.dumps(get(repo, cp["id"]))


# CP-12: a signed checkpoint with an unsafe path is still refused
def test_cp12_unsafe_path_refused(repo):
    cp = cpm.create(str(repo))
    path = os.path.join(cpm.store_dir(str(repo)), cp["id"] + ".json")
    data = json.load(open(path))
    data.pop("signature")
    data["files"]["../outside.txt"] = "0" * 64
    signing.sign(data)
    json.dump(data, open(path, "w"))
    with pytest.raises(cpm.RestoreError, match="unsafe path"):
        cpm.plan_restore(str(repo), get(repo, cp["id"]))


def test_cp05_undo_restores_untracked_original_file(repo):
    # notes.txt exists at the start of the task but isn't in git: only the backup can bring it back.
    (repo / "notes.txt").write_text("my local notes\n")
    sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect --force', repo)
    (repo / "notes.txt").unlink()
    cp = cpm.create(str(repo))
    (repo / "notes.txt").write_text("my local notes\n")  # back to its original content
    backup, _, deletes = cpm.restore(str(repo), get(repo, cp["id"]))
    assert deletes == ["notes.txt"] and not (repo / "notes.txt").exists()
    cpm.restore(str(repo), get(repo, backup["id"]))
    assert (repo / "notes.txt").read_text() == "my local notes\n"
