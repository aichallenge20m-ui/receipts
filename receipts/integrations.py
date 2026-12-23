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
    with open(path) as fh:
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


def claude_stop_hook(stdin=None, out=None):
    """Claude Code `Stop` hook. Blocks the stop while the receipt fails."""
    stdin, out = stdin or sys.stdin, out or sys.stdout
    try:
        event = json.load(stdin)
    except ValueError:
        event = {}
    root = event.get("cwd") or os.getcwd()
    from .state import repo_root
    root = repo_root(root)
    if not os.path.exists(os.path.join(root, RECEIPTS_DIR, "contract.json")):
        return 0  # no contract for this task: don't interfere

    receipt = verify(root, claim_text=_last_assistant_text(event))
    state_file = _state_path(root)
    try:
        with open(state_file) as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {"blocks": 0}

    if receipt["exit"] == 0:
        with open(state_file, "w") as fh:
            json.dump({"blocks": 0}, fh)
        out.write(json.dumps({"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext":
                  f"Receipts #{receipt['id']}: {_status(receipt)}"}}))
        return 0

    state["blocks"] = state.get("blocks", 0) + 1
    with open(state_file, "w") as fh:
        json.dump(state, fh)
    if state["blocks"] > MAX_BLOCKS:
        with open(state_file, "w") as fh:
            json.dump({"blocks": 0}, fh)
        cp_note = ""
        try:
            from . import checkpoint
            cp = checkpoint.create(root, note=f"handed over after {MAX_BLOCKS} failed attempts", kind="handover")
            cp_note = f" Saved checkpoint {cp['id']}; `receipts resume {cp['id']}` prints a handoff brief."
        except Exception:
            pass
        out.write(json.dumps({"systemMessage":
                  f"Receipts #{receipt['id']}: still {_status(receipt)} after {MAX_BLOCKS} attempts. "
                  "Stopping so a human can look. See .receipts/latest.json." + cp_note}))
        return 0

    feedback = "\n".join(f"{i+1}. {f}" for i, f in enumerate(receipt.get("fixes_for_agent", [])))
    reason = (f"Receipts #{receipt['id']} says {_status(receipt)} (attempt {state['blocks']}/{MAX_BLOCKS}). "
              f"Your work is not verified yet.\n{feedback}\n"
              "Fix these, then finish again. Do not edit tests, CI files or .receipts/.")
    out.write(json.dumps({"decision": "block", "reason": reason}))
    return 0


def install_claude(root, user_level=False):
    """Add the Stop hook to .claude/settings.json (merging with anything already there)."""
    base = os.path.expanduser("~") if user_level else root
    path = os.path.join(base, ".claude", "settings.json")
    try:
        with open(path) as fh:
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
    with open(path, "w") as fh:
        json.dump(settings, fh, indent=2)
        fh.write("\n")
    return path, True


def install_agents_md(root):
    path = os.path.join(root, "AGENTS.md")
    existing = open(path).read() if os.path.exists(path) else ""
    if "Definition of done (Receipts)" in existing:
        return path, False
    with open(path, "a") as fh:
        fh.write(("\n" if existing and not existing.endswith("\n\n") else "") + AGENTS_SNIPPET)
    return path, True
