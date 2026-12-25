"""Plug Receipts into coding agents so "done" is gated automatically."""

import json
import os
import sys

from .state import RECEIPTS_DIR
from .verify import verify

MAX_BLOCKS = 3  # after this many blocked stops in a row, let the agent stop and tell the human

AGENTS_SNIPPET = """\
## Definition of done (Receipts)

This repo uses Receipts to verify completion. Before you say a task is done:

1. Run `receipts verify --claim "<your final summary>"`.
2. Unless the outcome is VERIFIED, read "Feedback for the agent", fix the problems and run it again.
3. Only report done when the outcome is VERIFIED, and paste the receipt line into your reply.

Never edit `.receipts/`, `receipts.contract.json`, existing tests or CI files to make a check pass.
Never run `receipts approve` or `receipts init --force`; those are for the human.
"""


def _last_assistant_text(event):
    if event.get("last_assistant_message"):
        msg = event["last_assistant_message"]
        return msg if isinstance(msg, str) else json.dumps(msg)
    path = event.get("transcript_path")
    if not path or not os.path.exists(path):
        return ""
    last = ""
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            msg = entry.get("message") or {}
            if entry.get("type") != "assistant" and msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                text = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
            else:
                text = ""
            if text.strip():
                last = text
    return last


def _state_path(root):
    return os.path.join(root, RECEIPTS_DIR, "hook_state.json")


def _status(receipt):
    """Outcome plus the legacy verdict, e.g. 'VERIFIED (DONE)', so older parsers keep working."""
    o, v = receipt.get("outcome"), receipt["verdict"]
    return f"{o} ({v})" if o and o != v else v


def _event_root(event, agent):
    if agent == "cursor":
        roots = event.get("workspace_roots") or []
        return roots[0] if roots else os.getcwd()
    return event.get("cwd") or os.getcwd()


def stop_gate(event, agent="claude"):
    """Decide what an agent's stop hook should answer. Returns the JSON to print, or None for nothing.

    claude / codex: {"decision": "block", "reason": ...} makes the agent keep working.
    cursor:         {"followup_message": ...} is submitted as the next message (Cursor's stop hook).
    """
    from .state import repo_root
    root = repo_root(_event_root(event, agent))
    if not os.path.exists(os.path.join(root, RECEIPTS_DIR, "contract.json")):
        return None  # no contract for this task: don't interfere
    if agent == "cursor" and event.get("status", "completed") != "completed":
        return {}  # the user aborted or the run errored: nothing to verify

    receipt = verify(root, claim_text=_last_assistant_text(event))
    state_file = _state_path(root)
    try:
        with open(state_file, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {"blocks": 0}

    if receipt["exit"] == 0:
        with open(state_file, "w", encoding="utf-8") as fh:
            json.dump({"blocks": 0}, fh)
        line = f"Receipts #{receipt['id']}: {_status(receipt)}"
        if agent == "claude":
            return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": line}}
        if agent == "codex":
            return {"systemMessage": line}
        return {}

    state["blocks"] = state.get("blocks", 0) + 1
    with open(state_file, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    if state["blocks"] > MAX_BLOCKS:
        with open(state_file, "w", encoding="utf-8") as fh:
            json.dump({"blocks": 0}, fh)
        cp_note = ""
        try:
            from . import checkpoint
            cp = checkpoint.create(root, note=f"handed over after {MAX_BLOCKS} failed attempts", kind="handover")
            cp_note = f" Saved checkpoint {cp['id']}; `receipts resume {cp['id']}` prints a handoff brief."
        except Exception:
            pass
        msg = (f"Receipts #{receipt['id']}: still {_status(receipt)} after {MAX_BLOCKS} attempts. "
               "Stopping so a human can look. See .receipts/latest.json." + cp_note)
        return {} if agent == "cursor" else {"systemMessage": msg}

    feedback = "\n".join(f"{i+1}. {f}" for i, f in enumerate(receipt.get("fixes_for_agent", [])))
    reason = (f"Receipts #{receipt['id']} says {_status(receipt)} (attempt {state['blocks']}/{MAX_BLOCKS}). "
              f"Your work is not verified yet.\n{feedback}\n"
              "Fix these, then finish again. Do not edit tests, CI files or .receipts/.")
    if agent == "cursor":
        return {"followup_message": reason}
    return {"decision": "block", "reason": reason}


def stop_hook(agent="claude", stdin=None, out=None):
    stdin, out = stdin or sys.stdin, out or sys.stdout
    try:
        event = json.load(stdin)
    except ValueError:
        event = {}
    result = stop_gate(event, agent)
    if result is not None:
        out.write(json.dumps(result))
    return 0


def claude_stop_hook(stdin=None, out=None):
    """Claude Code `Stop` hook. Blocks the stop while the receipt fails."""
    return stop_hook("claude", stdin, out)


def install_claude(root, user_level=False):
    """Add the Stop hook to .claude/settings.json (merging with anything already there)."""
    base = os.path.expanduser("~") if user_level else root
    path = os.path.join(base, ".claude", "settings.json")
    try:
        with open(path, encoding="utf-8") as fh:
            settings = json.load(fh)
    except (OSError, ValueError):
        settings = {}
    hooks = settings.setdefault("hooks", {})
    changed = False
    wanted = [
        ("Stop", None, "receipts hook claude", 900),                                   # verify before finishing
        ("PreToolUse", "Edit|Write|MultiEdit|NotebookEdit|Bash", "receipts guard claude", 30),  # Scope Guard
    ]
    for event, matcher, command, timeout in wanted:
        groups = hooks.setdefault(event, [])
        if any(h.get("command") == command for g in groups for h in g.get("hooks", [])):
            continue
        group = {"hooks": [{"type": "command", "command": command, "timeout": timeout}]}
        if matcher:
            group = {"matcher": matcher, **group}
        groups.append(group)
        changed = True
    if not changed:
        return path, False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(settings, fh, indent=2)
        fh.write("\n")
    return path, True


def install_agents_md(root):
    path = os.path.join(root, "AGENTS.md")
    existing = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    if "Definition of done (Receipts)" in existing:
        return path, False
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(("\n" if existing and not existing.endswith("\n\n") else "") + AGENTS_SNIPPET)
    return path, True


def _merge_json(path, update):
    """Load JSON (or {}), let `update(data)` change it, write back if it returned True."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        data = {}
    except ValueError:
        raise SystemExit(f"receipts: {path} isn't valid JSON; fix it or remove it, then try again.")
    if not update(data):
        return path, False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    return path, True


def install_cursor(root):
    """Cursor native stop hook (.cursor/hooks.json): unverified work comes back as a follow-up message."""
    def update(data):
        data.setdefault("version", 1)
        stops = data.setdefault("hooks", {}).setdefault("stop", [])
        if any(h.get("command") == "receipts hook cursor" for h in stops):
            return False
        stops.append({"command": "receipts hook cursor", "timeout": 900})
        return True
    path, changed = _merge_json(os.path.join(root, ".cursor", "hooks.json"), update)
    claude = os.path.join(root, ".claude", "settings.json")
    double = os.path.exists(claude) and "receipts hook claude" in open(claude, encoding="utf-8").read()
    return path, changed, double


def install_codex(root):
    """Codex Stop hook (.codex/hooks.json, trusted projects): unverified work makes Codex continue."""
    def update(data):
        groups = data.setdefault("hooks", {}).setdefault("Stop", [])
        if any(h.get("command") == "receipts hook codex" for g in groups for h in g.get("hooks", [])):
            return False
        groups.append({"hooks": [{"type": "command", "command": "receipts hook codex", "timeout": 900}]})
        return True
    return _merge_json(os.path.join(root, ".codex", "hooks.json"), update)


def install_copilot(root):
    """GitHub Copilot reads .github/copilot-instructions.md. Advisory only."""
    path = os.path.join(root, ".github", "copilot-instructions.md")
    existing = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    if "Definition of done (Receipts)" in existing:
        return path, False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(("\n" if existing and not existing.endswith("\n\n") else "") + AGENTS_SNIPPET)
    return path, True


MCP_CLIENTS = ("claude", "cursor", "vscode", "codex")


def install_mcp(root, client):
    """Register `receipts mcp` with an MCP client, in the project's own config file."""
    entry = {"command": "receipts", "args": ["mcp"]}
    if client in ("claude", "cursor"):
        rel = ".mcp.json" if client == "claude" else os.path.join(".cursor", "mcp.json")

        def update(data):
            servers = data.setdefault("mcpServers", {})
            if "receipts" in servers:
                return False
            servers["receipts"] = dict(entry)
            return True
        return _merge_json(os.path.join(root, rel), update)
    if client == "vscode":
        def update(data):
            servers = data.setdefault("servers", {})
            if "receipts" in servers:
                return False
            servers["receipts"] = {"type": "stdio", **entry, "cwd": "${workspaceFolder}"}
            return True
        return _merge_json(os.path.join(root, ".vscode", "mcp.json"), update)
    if client == "codex":
        path = os.path.join(root, ".codex", "config.toml")
        existing = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        if "[mcp_servers.receipts]" in existing:
            return path, False
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(("\n" if existing and not existing.endswith("\n") else "")
                     + '[mcp_servers.receipts]\ncommand = "receipts"\nargs = ["mcp"]\n')
        return path, True
    raise ValueError(f"unknown MCP client: {client}")
