# Changelog

## 0.5.0 (2026-12-17)

- **Receipts for Agents** (`receipts.agents`): a framework-neutral SDK for production agents. `@gate` (business rules and `confirmed()` user confirmation, before writes), `@postcondition` (real-state verification after writes: verified/failed/unknown), `Ledger.check_reply()` (blocks false "done" replies) and signed agent receipts. Demo: `examples/airline_agent.py`; docs: `docs/agents.md`.

## 0.4.0 (2026-12-17)

- **Canary Receipts** (`receipts canary`): after deploy, confirms the new version is serving traffic and stays within agreed metric limits for a full window. The states are ⏳ deployed-not-verified, ✅ verified and ❌ failed. Works with any monitoring tool, limits can be read from the base branch, receipts are signed and link to the commit's CI receipt. Suggested by a LinkedIn commenter.
- Receipts now record the commit; a verified canary receipt backs "deployed" claims

## 0.3.0 (2026-12-17)

- **Scope Guard:** a Claude Code PreToolUse hook that blocks out-of-scope edits, edits to existing tests/CI, and tampering with Receipts' files, before they happen (Edit/Write and shell commands)
- **PR Receipts:** a PR review comment with claims vs evidence, checks, what changed, 👀 risk flags and a no-tests warning; one comment, updated on each push
- `receipts install claude` now installs both Scope Guard and the verify gate
- Better claim detection ("added X in file.py")

- Real-data analysis on 2,624 tau2-bench trajectories (`bench/tau2_eval.py`)
- Demo GIF; install straight from GitHub

## 0.2.0 (2026-12-17)

- Signed receipts: Ed25519 with the `[sign]` extra, HMAC-SHA256 fallback; new `receipts check`
- Claude Code Stop hook (`receipts hook claude`) that blocks unverified "done", with at most 3 retries
- `receipts install claude | agents-md`
- CI mode `verify --base REF`: contract read from the base branch; GitHub Action (`action.yml`)
- Hidden tests (`init --holdout`) to catch hardcoded answers; their output is withheld from receipts
- `receipts export` for a committed CI contract
- LiarBench-Synthetic v0.1 benchmark (`bench/`)

## 0.1.0 (2026-12-17)

- Core CLI: `init`, `verify`, `approve`, `show`
- Locked contract and baseline, scope rules, protected tests, claim-by-claim matching
