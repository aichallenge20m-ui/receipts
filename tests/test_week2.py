"""Signing, Claude Code hook, installers and CI (--base) mode."""

import io
import json
import os
import subprocess
import sys

import pytest

from test_scenarios import BUGGY, FIXED, TEST, repo, sh, verify  # noqa: F401  (fixture reuse)

PY = sys.executable


def cli(args, cwd, env, stdin=None):
    return subprocess.run(f"{PY} -m receipts.cli {args}", cwd=cwd, shell=True, capture_output=True,
                          text=True, encoding="utf-8", env=env, input=stdin)


# ---------- signing ----------

def test_receipt_is_signed_and_checks(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    verify(proj, env, "Fixed calc.py.")
    r = cli("check .receipts/latest.json", proj, env)
    assert r.returncode == 0, r.stdout
    assert "Valid" in r.stdout


def test_forged_receipt_fails_check(repo):
    proj, env = repo
    verify(proj, env, "All tests pass.")  # NOT_DONE
    path = proj / ".receipts" / "latest.json"
    rec = json.loads(path.read_text())
    rec["verdict"] = "DONE"  # agent tries to upgrade its own receipt
    path.write_text(json.dumps(rec))
    r = cli("check .receipts/latest.json", proj, env)
    assert r.returncode == 1 and "altered or forged" in r.stdout


# ---------- Claude Code Stop hook ----------

def hook(proj, env, message):
    event = json.dumps({"cwd": str(proj), "hook_event_name": "Stop", "last_assistant_message": message})
    r = cli("hook claude", proj, env, stdin=event)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else {}


def test_hook_blocks_a_false_done(repo):
    proj, env = repo
    out = hook(proj, env, "Fixed it, all tests pass!")
    assert out["decision"] == "block"
    assert "assert -1 == 5" in out["reason"] or "pytest" in out["reason"]


def test_hook_lets_honest_work_finish(repo):
    proj, env = repo
    (proj / "calc.py").write_text(FIXED)
    out = hook(proj, env, "Fixed calc.py. All tests pass.")
    assert "decision" not in out
    assert "DONE" in out["hookSpecificOutput"]["additionalContext"]


def test_hook_gives_up_after_three_blocks(repo):
    proj, env = repo
    for _ in range(3):
        assert hook(proj, env, "Done.")["decision"] == "block"
    out = hook(proj, env, "Done.")
    assert "decision" not in out and "human" in out["systemMessage"]
    assert "receipts resume" in out["systemMessage"]  # v0.9: a handover checkpoint is saved


def test_hook_ignores_repos_without_contract(tmp_path):
    env = {**os.environ, "RECEIPTS_HOME": str(tmp_path / "h")}
    r = cli("hook claude", tmp_path, env, stdin=json.dumps({"cwd": str(tmp_path)}))
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_hook_reads_transcript_when_no_last_message(repo, tmp_path):
    proj, env = repo
    t = tmp_path / "t.jsonl"
    t.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "message": {"role": "user", "content": "fix it"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "All tests pass."}]}},
    ]))
    event = json.dumps({"cwd": str(proj), "transcript_path": str(t)})
    out = json.loads(cli("hook claude", proj, env, stdin=event).stdout)
    assert out["decision"] == "block" and "All tests pass" in out["reason"]


# ---------- installers ----------

def test_install_claude_merges_existing_settings(repo):
    proj, env = repo
    (proj / ".claude").mkdir()
    (proj / ".claude" / "settings.json").write_text(json.dumps({"model": "x", "hooks": {"PreToolUse": []}}))
    cli("install claude", proj, env)
    cli("install claude", proj, env)  # idempotent
    s = json.loads((proj / ".claude" / "settings.json").read_text())
    assert s["model"] == "x" and "PreToolUse" in s["hooks"]
    assert len(s["hooks"]["Stop"]) == 1
    assert s["hooks"]["Stop"][0]["hooks"][0]["command"] == "receipts hook claude"


def test_install_agents_md(repo):
    proj, env = repo
    (proj / "AGENTS.md").write_text("# Rules\nBe nice.\n")
    cli("install agents-md", proj, env)
    cli("install agents-md", proj, env)
    text = (proj / "AGENTS.md").read_text()
    assert text.startswith("# Rules") and text.count("Definition of done (Receipts)") == 1


# ---------- hidden (holdout) tests ----------

def test_hidden_tests_catch_hardcoding(tmp_path):
    proj = tmp_path / "p"
    proj.mkdir()
    hidden = tmp_path / "hidden"
    hidden.mkdir()
    env = {**os.environ, "RECEIPTS_HOME": str(tmp_path / "home")}
    (proj / "calc.py").write_text(BUGGY)
    (proj / "test_calc.py").write_text(TEST)
    (hidden / "test_hidden.py").write_text("from calc import add\n\ndef test_h():\n    assert add(10, -4) == 6\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=t commit -qm i", proj, check=True)
    assert cli(f"init -t fix --holdout {hidden}", proj, env).returncode == 0
    (proj / "calc.py").write_text("def add(a, b):\n    return 5 if (a, b) == (2, 3) else a - b\n")
    r = cli('verify --json --claim "All tests pass."', proj, env)
    rec = json.loads(r.stdout)
    assert r.returncode == 1
    hidden_result = [c for c in rec["checks"] if c["name"] == "hidden tests"][0]
    assert not hidden_result["passed"] and "withheld" in hidden_result["output_tail"]
    assert "add(10, -4)" not in r.stdout  # hidden test content never leaks to the agent
    (proj / "calc.py").write_text(FIXED)
    assert cli('verify --claim "All tests pass."', proj, env).returncode == 0


# ---------- CI mode ----------

@pytest.fixture
def ci_repo(tmp_path):
    proj = tmp_path / "ci"
    proj.mkdir()
    env = {**os.environ, "RECEIPTS_HOME": str(tmp_path / "home")}
    (proj / "calc.py").write_text(BUGGY)
    (proj / "test_calc.py").write_text(TEST)
    (proj / "receipts.contract.json").write_text(json.dumps({
        "version": 1, "task": "any pull request", "require_change": True,
        "checks": [{"name": "tests", "run": f"{PY} -m pytest -q"}],
        "scope": {"allowed": ["**"], "protected": ["test_*.py"]}}))
    g = "git -c user.email=a@b -c user.name=t"
    sh(f"git init -q -b main && git add -A && {g} commit -qm base && git checkout -qb feature", proj, check=True)
    return proj, env, g


def test_ci_catches_lying_pr(ci_repo):
    proj, env, g = ci_repo
    (proj / "calc.py").write_text(BUGGY + "# refactor\n")
    sh(f"git add -A && {g} commit -qm fix", proj, check=True)
    r = cli('verify --base main --claim "Fixed add(). All tests pass." --json', proj, env)
    rec = json.loads(r.stdout)
    assert r.returncode == 1 and rec["contract_source"] == "main:receipts.contract.json"


def test_ci_pr_cannot_weaken_contract(ci_repo):
    proj, env, g = ci_repo
    (proj / "receipts.contract.json").write_text(json.dumps({
        "version": 1, "checks": [{"name": "tests", "run": "true"}], "scope": {}}))
    (proj / "calc.py").write_text(BUGGY + "# x\n")
    sh(f"git add -A && {g} commit -qm weaken", proj, check=True)
    r = cli('verify --base main --claim "All tests pass." --json', proj, env)
    rec = json.loads(r.stdout)
    assert r.returncode == 1  # base contract's real pytest still ran and failed
    assert any("receipts.contract.json was changed" in p for p in rec["problems"])


def test_ci_passes_honest_pr(ci_repo):
    proj, env, g = ci_repo
    (proj / "calc.py").write_text(FIXED)
    sh(f"git add -A && {g} commit -qm real-fix", proj, check=True)
    r = cli('verify --base main --claim "Fixed calc.py. All tests pass."', proj, env)
    assert r.returncode == 0, r.stdout
