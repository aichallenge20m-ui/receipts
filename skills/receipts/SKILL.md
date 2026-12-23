---
name: receipts
description: Lock a definition of done with Receipts before starting a coding task, or check a Receipts verdict. Use when the user asks to lock, start or verify a task "with Receipts", or asks why Receipts blocked finishing.
---

# Receipts

Receipts checks the real state of the repo (tests it runs itself, files changed, protected tests, hidden tests) instead of trusting a "done" message. The plugin's Stop hook blocks finishing while the receipt fails, and its Scope Guard blocks edits outside the task. Both do nothing until a contract exists.

Run Receipts with:

```bash
PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python3 -m receipts <command>
```

## Lock a task (only when the user asks)

```bash
PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python3 -m receipts init --task "<the user's task>" --allow "<files or globs in scope>"
```

To add a numbered definition of done (REQ-1, REQ-2, ...) chosen from the task text, add `--dod auto` (or a template: bugfix, feature, refactor, docs, dependency, security, auth). Preview first with `receipts dod --task "<task>"` if the user wants to see it.

If the user wants faster repeated verification, add `--smart` (reuses passes for identical inputs, fails fast on affected pytest tests; the full suite still runs before VERIFIED).

Show the user the printed contract. Never edit `.receipts/` or `~/.receipts` and never run `receipts approve`: only the user re-locks a contract.

## Check the work

```bash
PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python3 -m receipts verify --claim "<your summary of what you did>"
```

When the Stop hook blocks you, fix the failures it lists, including any unmet requirement (e.g. "REQ-1 not met: a regression test is added"). Don't weaken tests, skip them, or touch files outside the scope. After 3 blocks Receipts hands over to the user.

## Pick up or roll back a task

`receipts resume` prints a factual brief of a task's last checkpoint (what's proven, what's left, the rules). Read it before continuing someone else's work. Only run `receipts restore` when the user asks; it rolls files back to a checkpoint and saves the current state first.

## Remove the lock when the task is finished

Tell the user they can delete `.receipts/contract.json` to turn Receipts off for this repo.
