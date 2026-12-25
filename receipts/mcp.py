"""MCP server (v0.11): Receipts as tools for any MCP-capable agent. Standard library only.

Transport: stdio, newline-delimited JSON-RPC 2.0, as the Model Context Protocol specifies.
Run with `receipts mcp` (the client starts it; you don't run it yourself).

Tools offered to the agent:
  receipts_status       what the locked task asks for and where verification stands (read-only)
  receipts_verify       run the checks and write a signed receipt
  receipts_dod_preview  preview a definition of done for a task (read-only, locks nothing)
  receipts_checkpoint   save the task's current state
  receipts_resume       the factual handoff brief of a checkpoint (read-only)
  receipts_check        check a receipt's signature and whether it's stale (read-only)

Deliberately NOT offered: init, approve, restore and cache clear. Locking or re-approving the
definition of done, and rolling files back, are decisions for a person, not for the agent being checked.

Calling these tools is up to the agent, so MCP on its own is advisory. Enforcement comes from the
agent's stop hook (Claude Code, Codex, Cursor) or from CI.
"""

import contextlib
import io
import json
import os
import sys

from . import __version__

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = (
    "Receipts verifies coding work against a definition of done that a person locked before you started. "
    "Call receipts_status at the start to see what the task requires. Before you say a task is done, call "
    "receipts_verify with your summary as `claim`; unless the outcome is VERIFIED, fix what it reports and call it "
    "again. Never edit .receipts/, receipts.contract.json, existing tests or CI files to make a check pass.")

TOOLS = [
    {"name": "receipts_status", "title": "Task status",
     "description": "Show the locked task, its checks and numbered requirements, and the latest receipt's outcome "
                    "(and whether files changed since). Read-only.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "receipts_verify", "title": "Verify the work",
     "description": "Run the contract's checks independently of the agent, compare files with the locked baseline, judge "
                    "each requirement and write a signed receipt. Returns the outcome (VERIFIED, FAILED, UNVERIFIED, "
                    "INCOMPLETE, TAMPERED, BLOCKED) and what to fix. Call it before saying a task is done.",
     "inputSchema": {"type": "object", "properties": {
         "claim": {"type": "string", "description": "Your final summary of what you did"},
         "strict": {"type": "boolean", "description": "Treat claims or requirements without evidence as not verified"},
         "smart": {"type": "boolean", "description": "Reuse passes for identical inputs and fail fast on affected tests"},
         "mutate": {"type": "integer", "minimum": 0, "maximum": 50,
                    "description": "Plant up to N small bugs in changed lines (in a copy) to test the tests"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}},
    {"name": "receipts_dod_preview", "title": "Preview a definition of done",
     "description": "Show the numbered requirements Receipts would use for a task description. Locks nothing; only a "
                    "person can lock a contract (`receipts init`).",
     "inputSchema": {"type": "object", "properties": {
         "task": {"type": "string"},
         "template": {"type": "string", "description": "auto (default), bugfix, feature, refactor, docs, dependency, security or auth"}},
         "required": ["task"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "receipts_checkpoint", "title": "Save a checkpoint",
     "description": "Save the task's current file state (signed, outside the repo) so work can be resumed or rolled back.",
     "inputSchema": {"type": "object", "properties": {"note": {"type": "string"}}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "receipts_resume", "title": "Resume brief",
     "description": "Factual handoff brief for a checkpoint: what was proven, what's left, the rules. Read it before "
                    "continuing someone else's work. Read-only.",
     "inputSchema": {"type": "object", "properties": {
         "checkpoint": {"type": "string", "description": "Checkpoint id, 'latest' (default) or 'verified'"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "receipts_check", "title": "Check a receipt",
     "description": "Check a receipt's signature and whether files changed after it was written. Read-only.",
     "inputSchema": {"type": "object", "properties": {
         "file": {"type": "string", "description": "Receipt path (default .receipts/latest.json)"}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


class ToolError(Exception):
    pass


def _contract(root):
    from . import contract as ct
    _, cpath, _ = ct.paths(root)
    if not os.path.exists(cpath):
        raise ToolError("No contract in this repo. A person has to lock the task first with `receipts init`.")
    return ct.load_json(cpath)


def tool_status(root, args):
    from . import contract as ct
    c = _contract(root)
    lock = ct.read_lock(root) or {}
    locked = lock.get("contract_sha256") == ct.canonical_hash(c)
    data = {"task": c.get("task"), "locked": locked,
            "checks": [{"name": k["name"], "run": k["run"]} for k in c.get("checks", [])],
            "scope": c.get("scope", {}).get("allowed", ["**"]),
            "requirements": [{"id": r["id"], "text": r["text"], "required": r.get("required", True)}
                             for r in c.get("requirements", [])],
            "latest": None}
    latest = os.path.join(root, ".receipts", "latest.json")
    if os.path.exists(latest):
        from .verify import is_stale
        r = json.load(open(latest, encoding="utf-8"))
        data["latest"] = {"id": r.get("id"), "outcome": r.get("outcome") or r.get("verdict"),
                          "verified_at": r.get("verified_at"), "stale": is_stale(root, r)}
    lines = [f"Task: {data['task']}", f"Contract: {'locked' if locked else 'NOT locked (changed after approval)'}",
             "Checks: " + (", ".join(f"{k['name']} (`{k['run']}`)" for k in data["checks"]) or "none"),
             "Scope: " + ", ".join(data["scope"])]
    if data["requirements"]:
        lines.append("Definition of done:")
        lines += [f"  {r['id']}{'' if r['required'] else ' (advisory)'}: {r['text']}" for r in data["requirements"]]
    if data["latest"]:
        L = data["latest"]
        lines.append(f"Latest receipt #{L['id']}: {L['outcome']} at {L['verified_at']}"
                     + (" (STALE: files changed since)" if L["stale"] else ""))
    else:
        lines.append("No receipt yet. Call receipts_verify when you think you're done.")
    return "\n".join(lines), data, False


def tool_verify(root, args):
    from .verify import render, verify
    _contract(root)
    mutate = int(args.get("mutate") or 0)
    if mutate < 0 or mutate > 50:
        raise ToolError("mutate must be between 0 and 50")
    r = verify(root, claim_text=args.get("claim") or "", strict=bool(args.get("strict")),
               smart=bool(args.get("smart")), mutate=mutate)
    if r.get("outcome") == "BLOCKED" and "changes" not in r:
        return "\n".join(r.get("problems", [])), {"outcome": "BLOCKED", "exit": r.get("exit")}, True
    data = {"id": r["id"], "outcome": r["outcome"], "verdict": r["verdict"], "exit": r["exit"],
            "requirements": [{"id": q["id"], "status": q["status"]} for q in r.get("requirements", [])],
            "problems": r["problems"], "incomplete": r.get("incomplete", []), "fixes": r["fixes_for_agent"]}
    return render(r), data, False  # a FAILED receipt is a successful tool call with bad news


def tool_dod_preview(root, args):
    from . import contract as ct
    from . import dod
    task = (args.get("task") or "").strip()
    if not task:
        raise ToolError("task is required")
    detected = ct.detect_checks(root)
    try:
        reqs, info = dod.build(task, root, [c["name"] for c in detected], template_name=args.get("template") or "auto",
                               checks=detected)
    except ValueError as e:
        raise ToolError(str(e))
    text = "\n".join([f"Definition of done for: {task}", f"template: {info['template'] or 'generic'}"]
                     + dod.describe(reqs) + ["", "This locks nothing. A person locks it with `receipts init --dod`."])
    return text, {"template": info["template"], "requirements": reqs}, False


def tool_checkpoint(root, args):
    from . import checkpoint
    _contract(root)
    cp = checkpoint.create(root, note=args.get("note") or "", kind="manual")
    text = (f"Checkpoint {cp['id']} saved · "
            + (f"verified (receipt #{cp['receipt']['id']})" if cp["verified"] else "not verified"))
    return text, {"id": cp["id"], "verified": cp["verified"]}, False


def tool_resume(root, args):
    from . import checkpoint
    _contract(root)
    try:
        cp = checkpoint.get(root, args.get("checkpoint") or "latest")
    except RuntimeError as e:
        raise ToolError(str(e))
    if cp is None:
        raise ToolError("No checkpoint yet.")
    return checkpoint.resume_brief(root, cp), {"id": cp["id"], "verified": cp.get("verified"), "valid": cp["_valid"]}, False


def tool_check(root, args):
    from .signing import check
    from .verify import is_stale
    rel = args.get("file") or ".receipts/latest.json"
    path = os.path.realpath(os.path.join(root, rel))
    if not path.startswith(os.path.realpath(root) + os.sep):
        raise ToolError("file must be inside the repo")
    try:
        r = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ToolError(f"can't read {rel}: {e}")
    ok, msg = check(r)
    stale = is_stale(root, r) if ok else None
    text = ("✅ " if ok else "❌ ") + msg + ("" if not ok else
            " · STALE: files changed since" if stale else " · files unchanged since" if stale is False else "")
    return text, {"valid": ok, "stale": stale, "outcome": r.get("outcome") or r.get("verdict")}, not ok


HANDLERS = {"receipts_status": tool_status, "receipts_verify": tool_verify, "receipts_dod_preview": tool_dod_preview,
            "receipts_checkpoint": tool_checkpoint, "receipts_resume": tool_resume, "receipts_check": tool_check}


def handle(msg, root, session):
    """One JSON-RPC message in, a response dict (or None for notifications) out."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    is_notification = "id" not in msg
    if is_notification:
        if method == "notifications/initialized":
            session["initialized"] = True
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        session["version"] = version
        return _result(mid, {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": "receipts", "title": "Receipts by Ryze Technologies",
                                            "version": __version__},
                             "instructions": INSTRUCTIONS})
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        return _result(mid, {"tools": TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in HANDLERS:
            return _error(mid, -32602, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            return _error(mid, -32602, "arguments must be an object")
        spec = next(t for t in TOOLS if t["name"] == name)["inputSchema"]
        extra = set(args) - set(spec.get("properties", {}))
        missing = [k for k in spec.get("required", []) if k not in args]
        if extra or missing:
            return _error(mid, -32602, f"Invalid arguments: unexpected {sorted(extra)} missing {missing}")
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # nothing may write to the protocol stream
                text, data, is_error = HANDLERS[name](root, args)
        except ToolError as e:
            text, data, is_error = str(e), {"error": str(e)}, True
        except Exception as e:  # report, don't crash the server
            text, data, is_error = f"Receipts error: {type(e).__name__}: {e}", {"error": str(e)}, True
        return _result(mid, {"content": [{"type": "text", "text": text}], "structuredContent": data,
                             "isError": bool(is_error)})
    return _error(mid, -32601, f"Method not found: {method}")


def _result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(root=None, stdin=None, stdout=None):
    from .state import repo_root
    root = repo_root(root or os.environ.get("RECEIPTS_ROOT") or os.getcwd())
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    session = {}
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            resp = _error(None, -32700, "Parse error")
        else:
            if isinstance(msg, list):  # batches (older protocol versions)
                resp = [r for r in (handle(m, root, session) for m in msg) if r is not None] or None
            else:
                resp = handle(msg, root, session)
        if resp is not None:
            stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
            stdout.flush()
    return 0
