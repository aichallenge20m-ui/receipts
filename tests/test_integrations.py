"""v0.11 Integrations: MCP server, Codex and Cursor stop hooks, installers. Tests IN-01..IN-10."""

import io
import json
import os
import subprocess
import sys

import pytest

from receipts import integrations as it
from receipts import mcp

PY = sys.executable
GOOD = "def add(a, b):\n    return a + b\n"
BAD = "def add(a, b):\n    return a - b\n"


def sh(cmd, cwd, stdin=None):
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, encoding="utf-8", input=stdin)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    (proj / "calc.py").write_text(BAD)
    (proj / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", proj)
    monkeypatch.chdir(proj)
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect', proj)
    assert r.returncode == 0, r.stderr
    return proj


def rpc(root, *msgs):
    session = {}
    return [mcp.handle(m, str(root), session) for m in msgs]


def call(root, name, args=None, mid=9):
    return rpc(root, {"jsonrpc": "2.0", "id": mid, "method": "tools/call", "params": {"name": name, "arguments": args or {}}})[0]


# IN-01: initialize and version negotiation
def test_in01_initialize_echoes_supported_version(repo):
    r = rpc(repo, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})[0]
    res = r["result"]
    assert res["protocolVersion"] == "2025-06-18" and res["capabilities"] == {"tools": {"listChanged": False}}
    assert res["serverInfo"]["name"] == "receipts" and "receipts_verify" in res["instructions"]


def test_in01_unknown_version_gets_latest(repo):
    r = rpc(repo, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})[0]
    assert r["result"]["protocolVersion"] == mcp.PROTOCOL_VERSIONS[0]


# IN-02: the tool list, and what is deliberately missing
def test_in02_tools_list(repo):
    tools = rpc(repo, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})[0]["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == {"receipts_status", "receipts_verify", "receipts_dod_preview", "receipts_checkpoint",
                     "receipts_resume", "receipts_check"}
    for t in tools:
        assert t["inputSchema"]["type"] == "object" and t["description"]
    assert not any(w in n for n in names for w in ("init", "approve", "restore", "clear"))
    ro = {t["name"] for t in tools if t["annotations"].get("readOnlyHint")}
    assert ro == {"receipts_status", "receipts_dod_preview", "receipts_resume", "receipts_check"}


# IN-03: tool calls
def test_in03_status(repo):
    r = call(repo, "receipts_status")["result"]
    assert not r["isError"] and r["structuredContent"]["task"] == "Fix add" and r["structuredContent"]["locked"]
    assert "No receipt yet" in r["content"][0]["text"]


def test_in03_verify_failed_then_verified(repo):
    r = call(repo, "receipts_verify", {"claim": "Fixed add. Tests pass."})["result"]
    assert not r["isError"] and r["structuredContent"]["outcome"] == "FAILED" and r["structuredContent"]["fixes"]
    (repo / "calc.py").write_text(GOOD)
    r = call(repo, "receipts_verify", {"claim": "Fixed add."})["result"]
    assert r["structuredContent"]["outcome"] == "VERIFIED" and "RECEIPT #" in r["content"][0]["text"]
    s = call(repo, "receipts_status")["result"]["structuredContent"]
    assert s["latest"]["outcome"] == "VERIFIED" and s["latest"]["stale"] is False


def test_in03_dod_preview_locks_nothing(repo):
    before = (repo / ".receipts" / "contract.json").read_text()
    r = call(repo, "receipts_dod_preview", {"task": "Refactor the parser"})["result"]
    assert r["structuredContent"]["template"] == "refactor" and "locks nothing" in r["content"][0]["text"]
    assert (repo / ".receipts" / "contract.json").read_text() == before
    bad = call(repo, "receipts_dod_preview", {"task": "x", "template": "nonsense"})["result"]
    assert bad["isError"]


def test_in03_checkpoint_resume_check(repo):
    (repo / "calc.py").write_text(GOOD)
    call(repo, "receipts_verify")
    cp = call(repo, "receipts_checkpoint", {"note": "via mcp"})["result"]["structuredContent"]
    assert cp["verified"]
    brief = call(repo, "receipts_resume", {"checkpoint": cp["id"]})["result"]
    assert brief["content"][0]["text"].startswith("# Resume: Fix add")
    chk = call(repo, "receipts_check")["result"]
    assert not chk["isError"] and chk["structuredContent"]["valid"] and chk["structuredContent"]["stale"] is False


# IN-04: protocol errors and edge cases
def test_in04_errors(repo):
    unknown_tool, bad_args, bad_method, ping, note, invalid = rpc(
        repo,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "receipts_init", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "receipts_verify", "arguments": {"rm": "-rf"}}},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"id": 6, "method": "ping"},
    )
    assert unknown_tool["error"]["code"] == -32602 and bad_args["error"]["code"] == -32602
    assert bad_method["error"]["code"] == -32601 and ping["result"] == {} and note is None
    assert invalid["error"]["code"] == -32600
    missing = call(repo, "receipts_dod_preview", {})
    assert missing["error"]["code"] == -32602


def test_in04_no_contract_is_tool_error(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "h"))
    r = call(tmp_path, "receipts_verify")["result"]
    assert r["isError"] and "receipts init" in r["content"][0]["text"]


def test_in04_parse_error_and_batch(repo):
    out = io.StringIO()
    mcp.serve(root=str(repo), stdin=io.StringIO('not json\n[{"jsonrpc":"2.0","id":1,"method":"ping"},'
                                                '{"jsonrpc":"2.0","method":"notifications/initialized"}]\n'), stdout=out)
    lines = [json.loads(l) for l in out.getvalue().splitlines()]
    assert lines[0]["error"]["code"] == -32700 and lines[1] == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


# IN-05: nothing but protocol messages on stdout, even with noisy checks
def test_in05_stdout_stays_clean(repo):
    proc = sh(f"{PY} -m receipts mcp", repo, stdin="\n".join(json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "receipts_verify", "arguments": {"claim": "x"}}},
    ]) + "\n")
    lines = proc.stdout.splitlines()
    assert len(lines) == 2 and all(json.loads(l)["jsonrpc"] == "2.0" for l in lines)
    assert json.loads(lines[1])["result"]["structuredContent"]["outcome"] == "FAILED"


# IN-06: receipts_check can't read outside the repo
def test_in06_check_path_traversal(repo):
    r = call(repo, "receipts_check", {"file": "../../etc/passwd"})["result"]
    assert r["isError"] and "inside the repo" in r["content"][0]["text"]


# IN-07: stop gates for Codex and Cursor
def test_in07_codex_blocks_then_passes(repo):
    ev = {"cwd": str(repo), "hook_event_name": "Stop", "last_assistant_message": "Done.", "stop_hook_active": False}
    out = it.stop_gate(ev, "codex")
    assert out["decision"] == "block" and "not verified" in out["reason"]
    (repo / "calc.py").write_text(GOOD)
    out = it.stop_gate(ev, "codex")
    assert set(out) == {"systemMessage"} and "VERIFIED" in out["systemMessage"]


def test_in07_codex_hands_over_after_three(repo):
    ev = {"cwd": str(repo), "last_assistant_message": "Done."}
    for _ in range(3):
        assert it.stop_gate(ev, "codex")["decision"] == "block"
    out = it.stop_gate(ev, "codex")
    assert "decision" not in out and "human" in out["systemMessage"]


def test_in07_cursor_followup_and_pass(repo):
    ev = {"hook_event_name": "stop", "status": "completed", "loop_count": 0, "workspace_roots": [str(repo)]}
    out = it.stop_gate(ev, "cursor")
    assert set(out) == {"followup_message"} and "not verified" in out["followup_message"]
    (repo / "calc.py").write_text(GOOD)
    assert it.stop_gate(ev, "cursor") == {}


def test_in07_cursor_aborted_run_not_gated(repo):
    ev = {"status": "aborted", "workspace_roots": [str(repo)]}
    assert it.stop_gate(ev, "cursor") == {}


def test_in07_no_contract_no_output(tmp_path):
    assert it.stop_gate({"cwd": str(tmp_path)}, "codex") is None
    assert it.stop_gate({"workspace_roots": [str(tmp_path)], "status": "completed"}, "cursor") is None


def test_in07_cli_hook_codex(repo):
    ev = json.dumps({"cwd": str(repo), "last_assistant_message": "Done."})
    r = sh(f"{PY} -m receipts hook codex", repo, stdin=ev)
    assert r.returncode == 0 and json.loads(r.stdout)["decision"] == "block"
    r = sh(f"{PY} -m receipts hook cursor", repo, stdin=json.dumps({"workspace_roots": [str(repo)], "status": "completed"}))
    assert "followup_message" in json.loads(r.stdout)


# IN-08: installers
def test_in08_cursor_install_idempotent_and_warns_on_double(repo):
    path, changed, double = it.install_cursor(str(repo))
    data = json.loads(open(path).read())
    assert changed and data["version"] == 1 and data["hooks"]["stop"][0]["command"] == "receipts hook cursor"
    assert not double and it.install_cursor(str(repo))[1] is False
    it.install_claude(str(repo))
    assert it.install_cursor(str(repo))[2] is True
    out = sh(f"{PY} -m receipts install cursor", repo).stdout
    assert "verification may run twice" in out


def test_in08_cursor_merges_existing_hooks(repo):
    (repo / ".cursor").mkdir()
    (repo / ".cursor" / "hooks.json").write_text(json.dumps({"version": 1, "hooks": {"afterFileEdit": [{"command": "fmt"}]}}))
    it.install_cursor(str(repo))
    data = json.loads((repo / ".cursor" / "hooks.json").read_text())
    assert data["hooks"]["afterFileEdit"] == [{"command": "fmt"}] and data["hooks"]["stop"]


def test_in08_codex_install(repo):
    path, changed = it.install_codex(str(repo))
    data = json.loads(open(path).read())
    assert changed and data["hooks"]["Stop"][0]["hooks"][0]["command"] == "receipts hook codex"
    assert it.install_codex(str(repo))[1] is False


def test_in08_copilot_install(repo):
    path, changed = it.install_copilot(str(repo))
    assert changed and "receipts verify" in open(path).read() and not it.install_copilot(str(repo))[1]


@pytest.mark.parametrize("client,rel,key", [
    ("claude", ".mcp.json", "mcpServers"), ("cursor", ".cursor/mcp.json", "mcpServers"),
    ("vscode", ".vscode/mcp.json", "servers"),
])
def test_in08_mcp_json_clients(repo, client, rel, key):
    (repo / rel).parent.mkdir(exist_ok=True)
    (repo / rel).write_text(json.dumps({key: {"other": {"command": "x"}}}))
    path, changed = it.install_mcp(str(repo), client)
    data = json.loads(open(path).read())
    assert changed and data[key]["other"] == {"command": "x"}
    assert data[key]["receipts"]["command"] == "receipts" and data[key]["receipts"]["args"] == ["mcp"]
    if client == "vscode":
        assert data[key]["receipts"]["type"] == "stdio"
    assert it.install_mcp(str(repo), client)[1] is False


def test_in08_mcp_codex_toml(repo):
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text('model = "x"')
    path, changed = it.install_mcp(str(repo), "codex")
    text = open(path).read()
    assert changed and text.startswith('model = "x"\n[mcp_servers.receipts]') and 'args = ["mcp"]' in text
    assert it.install_mcp(str(repo), "codex")[1] is False


def test_in08_invalid_json_is_refused(repo):
    (repo / ".mcp.json").write_text("{broken")
    with pytest.raises(SystemExit):
        it.install_mcp(str(repo), "claude")
    assert (repo / ".mcp.json").read_text() == "{broken"


def test_in08_cli_install_mcp_all(repo):
    out = sh(f"{PY} -m receipts install mcp --client all", repo).stdout
    for c in ("claude", "cursor", "vscode", "codex"):
        assert c + ": registered" in out
    assert "up to the agent" in out


# IN-09: the Claude hook output is unchanged
def test_in09_claude_format_unchanged(repo):
    ev = {"cwd": str(repo), "last_assistant_message": "Done."}
    assert it.stop_gate(ev, "claude")["decision"] == "block"
    (repo / "calc.py").write_text(GOOD)
    out = it.stop_gate(ev, "claude")
    assert out["hookSpecificOutput"]["hookEventName"] == "Stop" and "DONE" in out["hookSpecificOutput"]["additionalContext"]


# IN-10: MCP --root
def test_in10_mcp_root_flag(repo, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": "receipts_status", "arguments": {}}}) + "\n"
    r = sh(f"{PY} -m receipts mcp --root {repo}", other, stdin=msg)
    assert json.loads(r.stdout)["result"]["structuredContent"]["task"] == "Fix add"


def test_in05_printing_tool_cannot_corrupt_stream(repo, monkeypatch):
    def noisy(root, args):
        print("debug output that must not reach the client")
        return "ok", {}, False
    monkeypatch.setitem(mcp.HANDLERS, "receipts_status", noisy)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)  # the real protocol stream, as when a client runs `receipts mcp`
    mcp.serve(root=str(repo), stdin=io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "receipts_status", "arguments": {}}}) + "\n"))
    monkeypatch.undo()
    lines = out.getvalue().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["result"]["content"][0]["text"] == "ok"


def test_in07_cursor_uses_workspace_root_not_cwd(repo, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    out = it.stop_gate({"status": "completed", "workspace_roots": [str(repo)]}, "cursor")
    assert out and "followup_message" in out


def test_in07_cursor_hands_over_silently(repo):
    ev = {"status": "completed", "workspace_roots": [str(repo)]}
    for _ in range(3):
        assert "followup_message" in it.stop_gate(ev, "cursor")
    assert it.stop_gate(ev, "cursor") == {}  # stop nagging; a checkpoint is saved for the person
    from receipts import checkpoint
    assert any(c["kind"] == "handover" for c in checkpoint.list_all(str(repo)))
