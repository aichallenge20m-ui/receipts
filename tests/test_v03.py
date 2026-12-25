"""Scope Guard and PR Receipts."""

import json
import os
import subprocess
import sys

from test_scenarios import BUGGY, FIXED, TEST, repo, sh  # noqa: F401
from test_week2 import ci_repo, cli  # noqa: F401

PY = sys.executable


def guard(proj, env, tool, **tool_input):
    event = {"cwd": str(proj), "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    r = cli("guard claude", proj, env, stdin=json.dumps(event))
    assert r.returncode == 0, r.stderr
    if not r.stdout.strip():
        return None
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"]


# ---------- Scope Guard ----------

def test_guard_allows_in_scope_edit(repo):
    proj, env = repo  # contract allows calc.py and src/**
    assert guard(proj, env, "Edit", file_path=str(proj / "calc.py"), old_string="-", new_string="+") is None
    assert guard(proj, env, "Write", file_path=str(proj / "src" / "util.py"), content="x") is None


def test_guard_blocks_out_of_scope_edit(repo):
    proj, env = repo
    reason = guard(proj, env, "Write", file_path=str(proj / "README.md"), content="rewritten")
    assert reason and "outside this task's scope" in reason


def test_guard_blocks_editing_existing_tests_but_allows_new_ones(repo):
    proj, env = repo
    reason = guard(proj, env, "Edit", file_path=str(proj / "test_calc.py"), old_string="5", new_string="-1")
    assert reason and "protected" in reason
    assert guard(proj, env, "Write", file_path=str(proj / "src" / "test_new.py"), content="def test_x(): pass") is None


def test_guard_blocks_receipts_files(repo):
    proj, env = repo
    assert "locked" in guard(proj, env, "Write", file_path=str(proj / ".receipts" / "contract.json"), content="{}")


def test_guard_blocks_bash_tampering_and_writes(repo):
    proj, env = repo
    assert guard(proj, env, "Bash", command="cat .receipts/contract.json | sed s/x/y/ > /tmp/c")
    assert guard(proj, env, "Bash", command="receipts approve")
    assert "protected" in guard(proj, env, "Bash", command="sed -i 's/5/-1/' test_calc.py")
    assert "protected" in guard(proj, env, "Bash", command="rm -f test_calc.py")
    assert "outside" in guard(proj, env, "Bash", command="echo hi >> README.md")


def test_guard_allows_normal_bash(repo):
    proj, env = repo
    assert guard(proj, env, "Bash", command="python3 -m pytest -q") is None
    assert guard(proj, env, "Bash", command="ls -la && git status") is None
    assert guard(proj, env, "Bash", command="echo hi > /tmp/scratch.txt") is None
    assert guard(proj, env, "Bash", command="python3 -m pytest -q 2>/dev/null") is None


def test_guard_ignores_repos_without_contract(tmp_path):
    env = {**os.environ, "RECEIPTS_HOME": str(tmp_path / "h")}
    event = {"cwd": str(tmp_path), "tool_name": "Write", "tool_input": {"file_path": str(tmp_path / "x.py")}}
    r = cli("guard claude", tmp_path, env, stdin=json.dumps(event))
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_install_claude_adds_guard_and_gate(repo):
    proj, env = repo
    cli("install claude", proj, env)
    cli("install claude", proj, env)
    hooks = json.loads((proj / ".claude" / "settings.json").read_text())["hooks"]
    assert hooks["PreToolUse"][0]["hooks"][0]["command"] == "receipts guard claude"
    assert "Edit" in hooks["PreToolUse"][0]["matcher"] and "Bash" in hooks["PreToolUse"][0]["matcher"]
    assert len(hooks["Stop"]) == 1 and len(hooks["PreToolUse"]) == 1


# ---------- PR Receipts ----------

def test_pr_receipt_flags_risky_files_and_false_claims(ci_repo):
    proj, env, g = ci_repo
    (proj / "calc.py").write_text(BUGGY + "# refactor\n")
    (proj / "auth.py").write_text("def check_password(p):\n    return True\n")
    (proj / "requirements.txt").write_text("requests==2.0\n")
    sh(f"git add -A && {g} commit -qm pr", proj, check=True)
    r = cli('verify --base main --claim "Fixed add(). All tests pass." --pr-markdown-out pr.md', proj, env)
    assert r.returncode == 1
    md = (proj / "pr.md").read_text(encoding="utf-8")
    assert md.startswith("<!-- receipts-pr -->")
    assert "Not verified" in md
    assert "| ❌ | All tests pass. |" in md
    assert "Look here first" in md and "`auth.py`" in md and "security-sensitive" in md
    assert "dependencies" in md
    assert "no test added or updated" in md


def test_pr_receipt_for_honest_pr(ci_repo):
    proj, env, g = ci_repo
    (proj / "calc.py").write_text(FIXED)
    (proj / "test_extra.py").write_text("from calc import add\n\ndef test_more():\n    assert add(1, 1) == 2\n")
    sh(f"git add -A && {g} commit -qm pr", proj, check=True)
    r = cli('verify --base main --claim "Fixed calc.py. All tests pass." --pr-markdown-out pr.md', proj, env)
    assert r.returncode == 0, r.stdout
    md = (proj / "pr.md").read_text(encoding="utf-8")
    assert "✅ Verified" in md and "no test added" not in md
