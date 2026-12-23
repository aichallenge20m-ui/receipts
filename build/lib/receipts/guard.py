"""Scope Guard: stop an agent *before* it edits files outside the contract.

Runs as a Claude Code PreToolUse hook. Receipts' verify step catches problems after the fact;
the guard prevents the most common ones while the agent is still working:
  - editing files outside the contract's allowed scope
  - editing or deleting existing tests / CI files (protected)
  - touching Receipts' own files (.receipts/, receipts.contract.json) or running approve/init
"""

import json
import os
import re
import sys

from . import contract as ct
from .state import RECEIPTS_DIR, matches, repo_root

FILE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
TAMPER_BASH = re.compile(
    r"(\.receipts\b|receipts\.contract\.json|\breceipts\s+(approve|init|export)\b|"
    r"\b(RECEIPTS_HOME|RECEIPTS_SIGNING)\b|~/\.receipts|\$HOME/\.receipts)")
WRITERS = {"rm", "mv", "cp", "tee", "truncate", "touch", "unlink", "chmod"}


def bash_write_targets(cmd):
    """Best-effort list of paths a shell command writes to (redirects, rm/mv/cp/tee, sed -i)."""
    import shlex
    targets = []
    for seg in re.split(r"&&|\|\||;|\|", cmd):
        seg = re.sub(r"(?<=[^\s\d>&])(>>?)", r" \1", seg)   # "hi>file" -> "hi >file"
        seg = re.sub(r"(\d?>>?)(?=[^\s>&])", r"\1 ", seg)   # "2>/dev/null" -> "2> /dev/null"
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        for i, t in enumerate(toks):
            if re.fullmatch(r"\d?>>?|&>", t) and i + 1 < len(toks):
                targets.append(toks[i + 1])
        if not toks:
            continue
        prog, args = os.path.basename(toks[0]), toks[1:]
        if prog in WRITERS:
            targets += [a for a in args if not a.startswith("-") and not re.fullmatch(r"\d?>>?|&>", a)]
        elif prog == "sed" and any(a.startswith("-i") or a == "--in-place" for a in args):
            files, skip, has_script_flag = [], False, False
            for a in args:
                if skip:
                    skip = False
                    continue
                if a in ("-e", "--expression", "-f", "--file"):
                    skip = has_script_flag = True
                    continue
                if not a.startswith("-"):
                    files.append(a)
            targets += files if has_script_flag else files[1:]  # else the first bare arg is the script
    return [t for t in targets if t not in ("/dev/null", "&1", "&2") and not t.startswith("&")]


def _decision(reason=None):
    if reason is None:
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": "Receipts Scope Guard: " + reason}}


def check(event):
    """Return (allowed: bool, reason). Pure function, easy to test."""
    root = repo_root(event.get("cwd") or os.getcwd())
    _, cpath, bpath = ct.paths(root)
    if not os.path.exists(cpath):
        return True, None  # no contract for this task: don't interfere
    try:
        contract = ct.load_json(cpath)
        baseline = ct.load_json(bpath)["files"] if os.path.exists(bpath) else {}
    except (OSError, ValueError, KeyError):
        return True, None
    scope = contract.get("scope", {})
    allowed, protected = scope.get("allowed", ["**"]), scope.get("protected", [])
    tool, args = event.get("tool_name", ""), event.get("tool_input") or {}

    def judge_path(raw):
        path = os.path.abspath(os.path.join(root, raw)) if not os.path.isabs(raw) else os.path.abspath(raw)
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        if rel.startswith("../"):
            return None  # outside the repo (e.g. /tmp scratch): not Receipts' business
        if rel == RECEIPTS_DIR or rel.startswith(RECEIPTS_DIR + "/") or rel == "receipts.contract.json":
            return f"{rel} belongs to Receipts and is locked. Don't edit it to make checks pass."
        if rel in baseline and matches(rel, protected):
            return (f"{rel} is an existing test/CI file and is protected. Fix the code instead; "
                    "new test files are allowed.")
        if not matches(rel, allowed):
            return f"{rel} is outside this task's scope ({', '.join(allowed)}). Only change files the task needs."
        return None

    if tool in FILE_TOOLS:
        raw = args.get("file_path") or args.get("notebook_path")
        reason = judge_path(raw) if raw else None
        return reason is None, reason
    if tool == "Bash":
        cmd = args.get("command", "")
        if TAMPER_BASH.search(cmd):
            return False, "this command touches Receipts' own files or commands, which only a person may change."
        for target in bash_write_targets(cmd):
            reason = judge_path(target)
            if reason:
                return False, reason
    return True, None


def claude_pretooluse(stdin=None, out=None):
    stdin, out = stdin or sys.stdin, out or sys.stdout
    try:
        event = json.load(stdin)
    except ValueError:
        return 0
    ok, reason = check(event)
    if not ok:
        out.write(json.dumps(_decision(reason)))
    return 0
