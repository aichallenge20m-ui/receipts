# Receipts for Claude Code

Two hooks make Claude prove its work:

- **Scope Guard** (`PreToolUse`): blocks, before it happens, any edit outside the locked scope, any change to existing tests or CI files, and any edit to Receipts' own files. It covers Edit/Write tools and common shell writes (`>`, `sed -i`, `rm`, `mv`, `cp`, `tee`…). New test files are allowed.
- **Verify gate** (`Stop`): when Claude tries to finish, Receipts re-runs the checks itself. If they fail, Claude is blocked and handed the exact failures. After 3 blocked attempts it hands over to you, so it never loops forever.

Both hooks do nothing in a repo where no task is locked.

## Option A: plugin (recommended, no pip)

In Claude Code:

```text
/plugin marketplace add aichallenge20m-ui/receipts
/plugin install receipts@ryze-receipts
```

Requirements: `python3` 3.9+ on your PATH. The plugin runs Receipts straight from its own files.

Then, at the start of a task:

> Lock this task with Receipts: fix the date parsing bug in `src/dates.py`.

Claude runs `receipts init` through the plugin's skill and shows you the contract. Work as usual. When Claude says it's done, the Stop hook verifies it.

Prefer to lock it yourself? Install the CLI and run `receipts init --task "..." --allow "src/dates.py"` in the repo.

## Option B: per-project hooks

```bash
pip install "ryze-receipts[sign] @ git+https://github.com/aichallenge20m-ui/receipts"
receipts install claude      # writes both hooks to .claude/settings.json
```

Use A or B, not both, or every check runs twice.

## Turning it off

Delete `.receipts/contract.json` in the repo, or disable the plugin with `/plugin`.

## Limits

- Receipts is only as strong as the checks in the contract. Weak tests give weak receipts; hidden tests help (`--holdout`).
- Scope Guard parses common shell write patterns. A determined agent with unrestricted shell access could find another way; the GitHub Action, which reads the contract from the base branch, is the tamper-proof backstop.
