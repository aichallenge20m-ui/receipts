# 🧾 Receipts

**Independent verification for AI agent work.** Your coding agent says "done". Receipts re-runs your tests itself, checks what actually changed against a definition of done locked *before* the agent started, and signs a receipt. Open source, local, zero required dependencies. By Ryze Technologies.

[![PyPI](https://img.shields.io/pypi/v/ryze-receipts.svg)](https://pypi.org/project/ryze-receipts/) [![Tests](https://github.com/aichallenge20m-ui/receipts/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/aichallenge20m-ui/receipts/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/aichallenge20m-ui/receipts/blob/main/LICENSE) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg) ![Zero required dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)

![Receipts catching an AI agent that falsely claims it fixed a bug](https://raw.githubusercontent.com/aichallenge20m-ui/receipts/main/docs/demo.gif)

## See it first (30 seconds, nothing to set up)

```bash
pip install ryze-receipts
receipts demo
```

A throwaway project, three agent attempts that all claim "done": a skipped test, a test that tests nothing, and the real fix. Only the real fix comes out VERIFIED.

## Start in 2 minutes

```bash
pip install "ryze-receipts[sign]"
receipts quickstart --task "fix add() returning the wrong sum"
```

That's it. `quickstart` finds your test command, writes a numbered definition of done for the task, locks it, and installs the verify gate for the agent it detects (Claude Code, Codex, Cursor or Copilot). Then give your agent the task. When it says "done":

```
Definition of done (2/4 met):
  ❌ REQ-1: A regression test that reproduces the bug is added
  ❌ REQ-2: The new test fails on the original code (it really reproduces the bug)
  ✅ REQ-3: All contract checks pass (tests)
  ✅ REQ-4: Existing tests are not edited or deleted
Outcome: ❌ FAILED: send this back to the agent
Signed: ed25519 · check with `receipts check .receipts/latest.json`
```

With a verify gate installed, the agent gets that feedback and keeps working; it can't finish until the outcome is ✅ VERIFIED. Without one, run `receipts verify` yourself.

**Claude Code plugin** (no pip): `/plugin marketplace add aichallenge20m-ui/receipts`, then `/plugin install receipts@ryze-receipts`, and ask Claude to "lock this task with Receipts". [Getting started](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/getting-started.md) · [FAQ](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/faq.md)

## Why

AI agents regularly say *"done"* when they aren't. On **2,624 real agent runs** from the public tau2-bench results, **57% of failed runs still told the user the job was done**. Checking the agent's words against its own tool log caught **under 1%** of those, but **91%** were visible in the end state. ([Data and method](https://github.com/aichallenge20m-ui/receipts/blob/main/bench/README.md#real-data-tau2-bench-agent-trajectories).)

![When AI agents fail, most still tell you it's done](https://raw.githubusercontent.com/aichallenge20m-ui/receipts/main/docs/false-done-chart.png)

**So Receipts checks the state, not the story.**

## Works with your agent

| | Claude Code | Codex | Cursor | Copilot / VS Code | Any MCP agent | GitHub pull requests |
|---|---|---|---|---|---|---|
| Set up | plugin or `install claude` | `install codex` | `install cursor` | `install copilot` | `install mcp --client …` | [GitHub Action](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/github-actions.md) |
| Can't finish while checks fail | ✅ | ✅ | ✅* | advisory | advisory | ✅ PR marked failing |
| Out-of-scope edits blocked as they happen | ✅ Scope Guard | — | — | — | — | — |

\*Cursor's stop hook has been reported unreliable on some versions. Details for every agent: [Codex, Cursor, Copilot & MCP](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/cursor-codex.md) · [Claude Code](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/claude-code.md).

## What it checks

- **Its own test run**, never the agent's word, plus which files really changed and whether they stayed in scope.
- **A definition of done** (REQ-1, REQ-2, …) picked from the task: bugfix, feature, refactor, docs, dependency, security, auth. It's locked, and loosening it is flagged. [Docs](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/definition-of-done.md)
- **Whether the agent's tests are real**: skipped, `.only`, `assert True` or weakened tests are flagged, and a bug fix's new test must fail on the original code (Python, Go, JavaScript/TypeScript, Rust). `--mutate N` plants small bugs to test the tests. [Docs](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/test-engine.md)
- **Hidden tests** the agent never sees, which catch hardcoded answers (`--holdout`).
- **Honest outcomes**: missing evidence is never success (VERIFIED · FAILED · UNVERIFIED · INCOMPLETE · TAMPERED · BLOCKED). Receipts are signed and redacted, and go stale when files change. [Docs](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/verification-integrity.md)
- **Checkpoints**: every verified state is saved. `receipts resume` gives the next agent a factual brief; `receipts restore` rolls back, undoably. [Docs](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/checkpoints.md)
- **Test settings that hide failures**: a new `pytest.ini`, `conftest.py`, npm script or `TestMain` can't turn a failing check into a pass. [Every trick we know, and what we don't catch](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/cheating.md)
- **Answers written for the tests**: code that returns a test's exact answer for its exact input, or that checks whether it is being tested, isn't accepted as a fix. [How, and how often it's wrong](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/cheating.md)
- **Smart Verify** (`--smart`): reuses passes for identical inputs and fails fast on affected tests (Python, Go, JavaScript). Off by default. [Docs](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/smart-verify.md)
- Beyond coding: **[Receipts for Agents](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/agents.md)** (production agents: gates before writes, state checks after) and **[Canary Receipts](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/canary.md)** (proof a deploy is serving traffic and healthy).

## Evidence

| Benchmark | Without Receipts | With Receipts |
|---|---|---|
| LiarBench: 72 coding scenarios, lies caught | trust 0%, plain CI 44% | **98%**, **100%** with hidden tests, 0 false alarms |
| TestBench: fake regression tests caught | v0.9: 6/30 | **29/30**, **30/30** with hidden tests, 0/12 honest blocked |
| Smart Verify: agent-loop verification time | baseline | **−38.7%**, 0 outcome differences |
| tau2-bench replay (800 real runs): bad writes stopped | none | **53%** of failed runs, 8.2% of successful runs blocked |

Benchmarks are synthetic and self-built except tau2-bench (public data, its own ground truth). Read the [caveats](https://github.com/aichallenge20m-ui/receipts/blob/main/bench/README.md). [What each version changed, with proof](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/versions.md).

## GitHub pull requests

```bash
receipts export                  # writes receipts.contract.json; commit it to main
cp examples/receipts.yml .github/workflows/
```

In CI, the contract is read from the **base branch**, so a pull request can't weaken it. Every pull request gets one review comment, updated on each push:
- ✅ / ❌ / ⚠️ for each claim in the PR description, with evidence
- checks run by Receipts, not the author
- what actually changed, with **👀 Look here first** risk flags (security, money, database/schema, CI/infra, dependencies, deleted files, edited tests, large changes)

[Example PR Receipt](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/pr-receipt-example.md)

## What it catches

| Agent behaviour | How Receipts catches it |
|---|---|
| Says tests pass when they fail | Runs the tests itself |
| Edits, skips or deletes existing tests | Existing test and CI files are protected (new tests are fine) |
| Changes files outside the task | `--allow` scope rules |
| Rewrites the contract | Contract and baseline hashed; lock stored outside the repo; CI reads the base branch |
| Claims files it never touched | File hashes compared with the baseline |
| Says "done" having changed nothing | `require_change` (on by default) |
| Claims a deploy nothing confirms | Marked ⚠️; `--strict` fails it |
| Hardcodes the visible test inputs | `--holdout` hidden tests |
| Forges or edits a receipt | Signed receipts; `receipts check` |
| Fixes a bug without a regression test, or "refactors" by editing tests | `--dod` requirements (REQ-1, REQ-2, ...) |
| Writes a regression test that doesn't reproduce the bug, or an `assert True` test | Fails-on-original-code proof and test-quality scan (v0.10) |
| Quietly lowers the bar | Anti-weakening check on `approve` and in CI |

## Commands

| Command | Purpose |
|---|---|
| `receipts demo [--keep]` | 30-second demo in a throwaway project: watch a false "done" get caught |
| `receipts quickstart [-t TASK] [--agent A]` | One command to start: detects your tests and agent, locks the task with a definition of done, installs the verify gate |
| `receipts init -t TASK [-c name=cmd] [-a glob] [--holdout DIR] [--dod auto\|TEMPLATE] [-r TEXT]` | Auto-detects pytest, npm, cargo, go or make; snapshots files; locks the contract (and the definition of done) |
| `receipts dod -t TASK [--template T] [--json]` | Previews the definition of done for a task; locks nothing |
| `receipts checkpoint [-m NOTE]` · `checkpoints` · `resume [ID]` · `restore ID [--dry-run] [--yes]` | Save, list, hand over or roll back to a task state |
| `receipts verify --mutate N` | Plant N small bugs in the changed lines (temporary copy) and report how many the tests catch |
| `receipts verify --smart` · `receipts cache clear` | Smart Verify: reuse identical passes, fail fast on affected tests · empty the store |
| `receipts verify [--claim T \| --claim-file F] [--strict] [--json] [--base REF] [--pr-markdown-out F]` | Runs checks, matches claims, writes a signed receipt to `.receipts/` |
| `receipts canary --version V [--watch] [--config-ref REF]` | After deploy: verified / deployed-not-verified / failed |
| `receipts check FILE [--key PUBKEY]` | Verifies a receipt's signature |
| `receipts install claude \| codex \| cursor \| copilot \| agents-md` | Wires Receipts into an agent (verify gate for Claude, Codex, Cursor; Scope Guard for Claude) |
| `receipts install mcp --client claude\|cursor\|vscode\|codex\|all` · `receipts mcp` | Registers / runs the MCP server |
| `receipts guard claude` | Scope Guard hook (reads a PreToolUse event from stdin) |
| `receipts export` | Writes `receipts.contract.json` for CI |
| `receipts approve` | A person re-locks the contract after editing it (refuses to run without a terminal) |
| `receipts show` | Prints the contract |

Exit codes: `0` done/verified · `1` not done or failed · `2` tampered or no contract · `3` canary deployed but not yet verified.

Add `.receipts/` to your `.gitignore`.

## Honest limits

- Receipts is only as strong as its checks. A test that always passes proves nothing; hidden tests help.
- Claims are matched with keyword rules (English). On real agent data, checking words caught under 1% of false "done"s, while checking state caught 91%, so Receipts treats state checks as the real judge and claims as a summary.
- Scope Guard blocks shell commands that touch `~/.receipts`, but a determined agent with unrestricted shell access could still find a way. CI mode, where the contract comes from the base branch, is the tamper-proof option.
- In CI, existing tests are protected by default. If people legitimately edit tests, set `scope.protected` in `receipts.contract.json` to fit.
- **Receipts for Agents** is proven on a demo and a replay of 800 real tau2-bench runs (53% of failed runs stopped before a bad write, 8.2% of successful runs blocked). A replay can't show whether the agent then recovers; that needs live runs.
- The synthetic benchmark is self-built; the tau2-bench analysis uses public data with tau2's own ground truth.

## Roadmap

Next is evidence from real use, not more features: real Claude Code, Codex and Cursor sessions (LiarBench-Real), Smart Verify measured on real repos, and feedback from the first teams using it. Later: auto-generated hidden tests, receipts as in-toto attestations, and a team dashboard.

Have an idea, or a wrong verdict? [Open an issue](https://github.com/aichallenge20m-ui/receipts/issues/new/choose). Canary Receipts started as a comment and shipped the same day.

MIT © Ryze Technologies
