"""`receipts quickstart`: one command to lock a task and wire in the agent."""

import json
import os
import subprocess
import sys

import pytest

from receipts import cli

PY = sys.executable


@pytest.fixture
def proj(tmp_path, monkeypatch):
    p = tmp_path / "p"
    p.mkdir()
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "h"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (p / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (p / "test_calc.py").write_text("from calc import add\n\ndef test_a():\n    assert add(2, 3) == 5\n")
    (p / "pyproject.toml").write_text("")
    subprocess.run("git init -q", cwd=p, shell=True, check=True)
    return p


def qs(p, args):
    return subprocess.run(f"{PY} -m receipts quickstart {args}", cwd=p, shell=True, capture_output=True, text=True, encoding="utf-8")


@pytest.mark.parametrize("marker,agent", [(".claude", "claude"), (".cursor", "cursor"), (".codex", "codex"),
                                          (".github/copilot-instructions.md", "copilot")])
def test_detects_agent(proj, marker, agent):
    path = proj / marker
    if "." in path.name and path.suffix:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    else:
        path.mkdir(parents=True)
    assert cli._detect_agent(str(proj)) == agent


def test_without_task_explains_and_locks_nothing(proj):
    r = qs(proj, "")
    assert r.returncode == 0 and "checks found: tests" in r.stdout and "--task" in r.stdout
    assert not (proj / ".receipts").exists()


def test_with_task_locks_dod_and_installs_claude(proj):
    (proj / ".claude").mkdir()
    r = qs(proj, '--task "Fix add returning the wrong sum"')
    assert r.returncode == 0, r.stderr
    c = json.loads((proj / ".receipts" / "contract.json").read_text())
    assert [q["id"] for q in c["requirements"]][:2] == ["REQ-1", "REQ-2"]
    settings = (proj / ".claude" / "settings.json").read_text()
    assert "receipts hook claude" in settings and "receipts guard claude" in settings
    assert "checks it automatically" in r.stdout


def test_codex_agent_flag(proj):
    r = qs(proj, '--task "Add a sub function" --agent codex')
    assert r.returncode == 0 and (proj / ".codex" / "hooks.json").exists() and "/hooks" in r.stdout


def test_no_agent_tells_you_to_verify_yourself(proj):
    r = qs(proj, '--task "Add a sub function" --agent none')
    assert r.returncode == 0 and "run `receipts verify`" in r.stdout


def test_refuses_to_replace_a_locked_task(proj):
    assert qs(proj, '--task "one" --agent none').returncode == 0
    r = qs(proj, '--task "two" --agent none')
    assert r.returncode == 2 and "--force" in r.stderr
    assert qs(proj, '--task "two" --agent none --force').returncode == 0
