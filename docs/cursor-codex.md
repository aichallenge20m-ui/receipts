# Receipts with Cursor, Codex and other agents

```bash
pip install "ryze-receipts[sign] @ git+https://github.com/aichallenge20m-ui/receipts"
receipts init --task "..." --allow "src/**"
receipts install agents-md
```

`receipts install agents-md` adds a "Definition of done" section to `AGENTS.md`, which Cursor, Codex and other agents read. It tells the agent to run `receipts verify` before reporting done, to fix whatever fails, and never to touch Receipts' files or existing tests.

## What is and isn't enforced

| | Claude Code (hooks/plugin) | Cursor / Codex via AGENTS.md | GitHub Action |
|---|---|---|---|
| Agent is told the rules | ✅ | ✅ | n/a |
| Out-of-scope edits blocked as they happen | ✅ | ❌ (instruction only) | n/a |
| Can't finish while checks fail | ✅ | ❌ (instruction only) | ✅ PR is marked failing |
| Contract can't be weakened by the agent | Mostly (lock outside repo) | Mostly (lock outside repo) | ✅ read from base branch |

With AGENTS.md, a compliant agent runs the check itself, but nothing stops one from skipping it. To be sure, either run `receipts verify` yourself when the agent says done, or let the [GitHub Action](github-actions.md) verify every pull request.
