# Receipts with Cursor, Codex, Copilot, VS Code and any MCP agent (v0.11)

```bash
pip install "ryze-receipts[sign]"
receipts init --task "..." --allow "src/**"     # a person locks the task first
receipts install codex       # or: cursor · copilot · mcp --client all · agents-md
```

## What is and isn't enforced

Be clear about this before relying on it. "Enforced" means the agent can't finish, or can't make the edit, while Receipts says no. "Advisory" means the agent is asked or given tools, and a well-behaved agent will use them, but nothing forces it.

| | Claude Code | Codex | Cursor | Copilot / VS Code | Any agent via MCP only | GitHub Action |
|---|---|---|---|---|---|---|
| Install | `install claude` or the plugin | `install codex` | `install cursor` | `install copilot`, `install mcp --client vscode` | `install mcp --client …` | `uses: …/receipts@v0` |
| Can't finish while checks fail | ✅ Stop hook | ✅ Stop hook | ✅ stop hook ¹ | ❌ advisory | ❌ advisory | ✅ PR marked failing |
| Out-of-scope edits blocked as they happen | ✅ Scope Guard | ❌ | ❌ | ❌ | ❌ | n/a |
| Agent can call verify / status / checkpoint / resume as tools | ✅ via MCP | ✅ via MCP | ✅ via MCP | ✅ via MCP | ✅ | n/a |
| Contract can't be weakened by the agent | Mostly (lock outside repo) | Mostly | Mostly | Mostly | Mostly | ✅ read from the base branch |

¹ Cursor's stop hook sends unverified work back as a follow-up message. Users have reported this as unreliable on some Cursor versions and on Windows, so check the Hooks output panel the first time.

For a guarantee whatever the agent does, let the [GitHub Action](github-actions.md) verify every pull request.

## Codex

```bash
receipts install codex            # writes .codex/hooks.json (Stop hook)
receipts install mcp --client codex   # adds [mcp_servers.receipts] to .codex/config.toml
```

When Codex tries to finish, the Stop hook runs `receipts verify`. If the outcome isn't VERIFIED, it answers `{"decision": "block", "reason": …}` and Codex keeps working, with the receipt's fixes as its next prompt. After 3 blocked attempts it lets Codex stop, saves a checkpoint and tells you. Codex loads project hooks and project config only for trusted projects; review the hook with `/hooks`.

## Cursor

```bash
receipts install cursor           # writes .cursor/hooks.json (stop hook)
receipts install mcp --client cursor  # writes .cursor/mcp.json
```

The stop hook runs `receipts verify` when the agent finishes. Unverified work comes back as a follow-up message (`followup_message`), up to 3 times. Runs the user aborted aren't checked. Cursor also runs Claude Code hooks from `.claude/settings.json`; if you installed both, verification runs twice, and the installer warns you.

## GitHub Copilot and VS Code

```bash
receipts install copilot              # appends to .github/copilot-instructions.md
receipts install mcp --client vscode  # writes .vscode/mcp.json
```

Both are advisory: Copilot is told the rules and gets the tools. Use the GitHub Action to enforce.

## MCP server

`receipts mcp` is a Model Context Protocol server over stdio, using the standard library only. Clients start it themselves; the installers register it:

| Client | File written | Format |
|---|---|---|
| Claude Code (and VS Code's portable format) | `.mcp.json` | `mcpServers` |
| Cursor | `.cursor/mcp.json` | `mcpServers` |
| VS Code | `.vscode/mcp.json` | `servers`, `"type": "stdio"`, `"cwd": "${workspaceFolder}"` |
| Codex | `.codex/config.toml` | `[mcp_servers.receipts]` |

Tools:

| Tool | Does | Changes anything? |
|---|---|---|
| `receipts_status` | the locked task, checks, requirements, latest outcome and whether it's stale | no |
| `receipts_verify` | runs the checks and writes a signed receipt (`claim`, `strict`, `smart`, `mutate`) | writes a receipt |
| `receipts_dod_preview` | the definition of done a task would get | no |
| `receipts_checkpoint` | saves the current state | writes a checkpoint |
| `receipts_resume` | the factual handoff brief | no |
| `receipts_check` | a receipt's signature and staleness (files inside the repo only) | no |

Not offered as tools: `init`, `approve`, `restore` and `cache clear`. Locking or loosening the definition of done, and rolling files back, are for a person, not for the agent being checked.

The server answers `initialize` with the client's protocol version when it supports it (2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05), and nothing but protocol messages ever reaches stdout. If the client starts it outside the repo, pass `receipts mcp --root /path/to/repo` or set `RECEIPTS_ROOT`.

Interop-tested with the official MCP Python SDK client (mcp 2.4.1, protocol 2025-11-25): `bench/mcp_interop.py`. Real Cursor, Codex and VS Code sessions haven't been recorded yet.

## AGENTS.md

`receipts install agents-md` adds a "Definition of done" section to `AGENTS.md`, which many agents read. It's instructions only; combine it with a stop hook or CI.
