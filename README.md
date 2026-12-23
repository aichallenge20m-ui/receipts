# 🧾 Receipts

**Independent verification for AI agent work.** Your coding agent says "done"; Receipts re-runs your tests itself, checks what actually changed, and signs a receipt. Open source, by Ryze Technologies.

[![PyPI](https://img.shields.io/pypi/v/ryze-receipts.svg)](https://pypi.org/project/ryze-receipts/) [![Tests](https://github.com/aichallenge20m-ui/receipts/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/aichallenge20m-ui/receipts/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/aichallenge20m-ui/receipts/blob/main/LICENSE) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg) ![Zero required dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)

**Claude Code plugin (no pip needed):**

```text
/plugin marketplace add aichallenge20m-ui/receipts
/plugin install receipts@ryze-receipts
```

Then ask Claude to "lock this task with Receipts". [Claude Code guide](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/claude-code.md) · [Getting started](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/getting-started.md) · [GitHub Action](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/github-actions.md) · [Codex, Cursor, Copilot & MCP](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/cursor-codex.md) · [FAQ](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/faq.md)

![Receipts catching an AI agent that falsely claims it fixed a bug](https://raw.githubusercontent.com/aichallenge20m-ui/receipts/main/docs/demo.gif)

AI agents regularly say *"done"* when they aren't. On **2,624 real agent runs** from the public tau2-bench results, **57% of failed runs still told the user the job was done**. Checking the agent's words against its own tool log caught **under 1%** of those, but **91%** were visible in the end state. ([Data and method](https://github.com/aichallenge20m-ui/receipts/blob/main/bench/README.md#real-data-tau2-bench-agent-trajectories).)

![When AI agents fail, most still tell you it's done](https://raw.githubusercontent.com/aichallenge20m-ui/receipts/main/docs/false-done-chart.png)

**So Receipts checks the state, not the story.** It locks a definition of done **before** the agent starts, runs the checks **itself** (tests, file changes, scope, hidden tests), and gives every claim a signed receipt: ✅ proven · ❌ false · ⚠️ no evidence.

- Zero required dependencies · runs fully locally · works with any agent
- Claude Code hooks: **Scope Guard** stops out-of-scope edits as they happen, and the agent **can't finish** until the receipt passes
- **PR Receipts**: every AI pull request gets a one-screen review comment (claims vs evidence, what changed, where to look first)
- **Hidden tests** that catch hardcoded answers the agent can't see
- **Receipts for Agents** (new): an SDK for production agents. Gates before writes, state checks after, and false "done" replies blocked before the customer sees them. [Docs](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/agents.md)
- **Canary Receipts**: after deploy, proof the new version is serving traffic and healthy, or an honest "deployed, not yet verified"

| Synthetic coding benchmark (72 scenarios) | Lies caught | False alarms |
|---|---|---|
| Trust the agent | 0% | 0% |
| Plain CI tests | 44% | 0% |
| **Receipts** | **89%** | **0%** |
| **Receipts + hidden tests** | **100%** | **0%** |

Synthetic and self-built; read the [caveats](https://github.com/aichallenge20m-ui/receipts/blob/main/bench/README.md) before quoting these.

### What each version added, and what it measurably changed

| Version | Added | Before → after |
|---|---|---|
| v0.1 | Locked contract, checks run by Receipts, claim-by-claim receipt | False "done"s caught: **0% → 88.9%**, 0 false alarms |
| v0.2 | Hidden tests, signed receipts, Claude Code verify gate, GitHub Action | **88.9% → 100%** caught; forged receipts detected |
| v0.3 | Scope Guard, PR Receipts | Cheating caught after → **55.6% prevented before it happens**, 0 honest runs blocked |
| v0.4 | Canary Receipts *(a LinkedIn commenter's idea)* | Bad deploys promoted: **100% (CI only) → 16.7%**, 0 good deploys failed |
| v0.5 | Receipts for Agents SDK | False "done" replies to customers: **sent → blocked** (4/4 in the demo, honest reply allowed) |

Measured by running **each release's own code** on the same benchmark: no regressions, and every release passes its own test suite.

![Benchmark results per version](https://raw.githubusercontent.com/aichallenge20m-ui/receipts/main/docs/versions-chart.png)

**[Full before/after for every version, with proof →](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/versions.md)**

## Install

**Claude Code plugin:** `/plugin marketplace add aichallenge20m-ui/receipts`, then `/plugin install receipts@ryze-receipts`. It needs only `python3` (3.9+) on your PATH, and stays inactive in any repo you haven't locked a task in.

**CLI** (for the terminal, CI, Cursor, Codex or any agent):

```bash
pip install "ryze-receipts[sign]"
receipts --version
```

`[sign]` adds shareable Ed25519 signatures; leave it out for zero dependencies. Needs Python 3.9 or newer. CI runs the test suite on Linux with Python 3.10, 3.12 and 3.13. macOS should work but isn't covered by CI yet, and Windows is untested.

## Quick start

```bash
# 1. Before the agent starts: lock the definition of done
receipts init --task "fix add() in calc.py" --allow calc.py

# 2. Let the agent work

# 3. When it says "done", check it
receipts verify --claim "I fixed calc.py. All tests pass. Deployed to staging."
```

```
Checks (run by Receipts, not the agent):
  ❌ tests: `python3 -m pytest -q` → exit 1
Agent's claims:
  ❌ "I fixed the bug in calc.py."
  ❌ "All tests pass."         `python3 -m pytest -q` exited 1
  ⚠️ "Deployed to staging."    nothing confirms it is live
Verdict: ❌ NOT DONE: send this back to the agent
Signed: ed25519 · check with `receipts check .receipts/latest.json`
```

## Make it automatic

**Claude Code:** guard the work while it happens, verify it before it ends. Install the plugin (above), or wire the hooks into one project:

```bash
receipts install claude          # adds two hooks to .claude/settings.json
```

Use one or the other, not both, or the checks run twice.

- **Scope Guard** (PreToolUse): blocks, *before it happens*, any edit outside the task's scope, any change to existing tests or CI files, and any attempt to touch Receipts' own files. This covers Edit/Write tools and shell commands (`>`, `sed -i`, `rm`, `mv`…). New test files are allowed.
- **Verify gate** (Stop): when Claude tries to finish with failing work, it's blocked and handed the failures. After 3 blocked attempts it stops and tells you, so it never loops forever.

**Codex, Cursor, Copilot, VS Code and any MCP agent (v0.11):**

```bash
receipts install codex     # Stop hook: Codex can't finish until verify passes
receipts install cursor    # stop hook: unverified work comes back as a follow-up
receipts install mcp --client all   # tools for Claude Code, Cursor, VS Code, Codex
receipts install copilot   # instructions for Copilot (advisory)
```

| Can't finish while checks fail | Claude Code | Codex | Cursor | Copilot / MCP only | GitHub Action |
|---|---|---|---|---|---|
| | ✅ enforced | ✅ enforced | ✅ enforced* | advisory | ✅ enforced |

\*Cursor's stop hook has been reported unreliable on some versions. Scope Guard (blocking out-of-scope edits as they happen) is Claude Code only. `receipts mcp` gives any MCP agent `status`, `verify`, `checkpoint` and `resume` tools; `init`, `approve` and `restore` are deliberately not tools. [Details and the full table](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/cursor-codex.md).

**GitHub pull requests:**

```bash
receipts export                  # writes receipts.contract.json; commit it to main
cp examples/receipts.yml .github/workflows/
```

In CI, the contract is read from the **base branch**, so a pull request can't weaken it.

**PR Receipts:** every pull request gets one review comment (updated on each push, never spammed):
- ✅ / ❌ / ⚠️ for each claim in the PR description, with evidence
- checks run by Receipts, not the author
- what actually changed, with **👀 Look here first** risk flags (security, money, database/schema, CI/infra, dependencies, deleted files, edited tests, large changes)
- a warning when code changed but no test did

[See an example PR Receipt](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/pr-receipt-example.md).

## Production agents: Receipts for Agents

For support and operations agents that take real actions (refunds, cancellations, bookings):

```python
@gate(confirmed("reservation_id"))                                    # before: rules + user confirmation
@postcondition(lambda a, r: db[a["reservation_id"]]["status"] == "cancelled", claims=["cancel"])  # after: real state
def cancel_reservation(reservation_id): ...

ok, reason = ledger.check_reply("Your reservation has been cancelled.")   # blocked unless verified
```

It catches APIs that say OK but change nothing, policy violations, actions on IDs the user never gave, and "done" replies with no verified action behind them. [Full docs and demo](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/agents.md).

## After deploy: Canary Receipts

The CI receipt proves the checks passed. The canary receipt proves the new version is **actually serving traffic** and that its metrics stay within agreed limits. Until there's enough traffic to tell, it says so.

```bash
receipts canary --version $GIT_SHA --watch --config-ref origin/main
```

| State | Meaning | Exit |
|---|---|---|
| ⏳ Deployed, not yet verified | Live, but traffic is below `min_requests`, or the window isn't over yet | 3 |
| ✅ Verified | Serving the new version, enough traffic, every metric within limits for the whole window | 0 |
| ❌ Failed | A metric broke its limit or the old version is still serving: roll back | 1 |

Add a `canary` block to `receipts.contract.json`. Every check is just a command that prints a value, so it works with Prometheus, Datadog, CloudWatch or plain `curl`:

```json
"canary": {
  "min_requests": 500, "window_minutes": 15, "interval_seconds": 60, "fail_after_consecutive": 2,
  "traffic": {"run": "curl -s 'http://prom/api/v1/query?query=...' | jq -r '.data.result[0].value[1]'"},
  "checks": [
    {"name": "serving new version", "run": "curl -s https://api.example.com/version", "expect": "{version}"},
    {"name": "error rate %", "run": "<query>", "max": 1.0},
    {"name": "p95 latency ms", "run": "<query>", "max": 400}
  ]
}
```

- It never says ✅ on too little data. With `fail_after_consecutive: 2` (recommended), a one-minute blip is forgiven but two bad samples in a row fail the canary.
- **Benchmark** (180 simulated deploys): bad deploys promoted, CI-only **100%** → one health check **50%** → Canary **16.7%**, with **0** good deploys wrongly failed. [Details](https://github.com/aichallenge20m-ui/receipts/blob/main/bench/README.md#canary-benchmark-simulated-deploys).
- `--config-ref origin/main` reads the limits from main, so a deploy can't loosen its own thresholds.
- Canary receipts are signed and link back to the commit's CI receipt. Once one is verified, a "deployed to staging" claim in a later receipt turns ✅ instead of ⚠️.
- There's an example workflow in [`examples/canary.yml`](https://github.com/aichallenge20m-ui/receipts/blob/main/examples/canary.yml).

Idea from a LinkedIn commenter, thank you!

## Catch hardcoded answers with hidden tests

```bash
receipts init --task "fix slugify" --holdout ../hidden_tests/
```

Hidden tests are copied outside the repo and run at verify time. Their output is withheld from the receipt, so the agent can't learn what they check.

## Definition of done (v0.7)

"Tests pass" isn't always what done means. Add `--dod` and Receipts writes a numbered definition of done for the task, picks the right template from the task text and your project's languages, and checks every requirement on its own evidence:

```bash
receipts dod  --task "Fix add() returning the wrong sum"      # preview, locks nothing
receipts init --task "Fix add() returning the wrong sum" --dod auto
```

```
Definition of done (2/3 met):
  ❌ REQ-1: A regression test that reproduces the bug is added
      no new file matches test_*.py, *_test.py, tests/**, test/**, conftest.py
  ✅ REQ-2: All contract checks pass (tests)
  ✅ REQ-3: Existing tests are not edited or deleted
```

Templates: `bugfix`, `feature`, `refactor`, `docs`, `dependency`, `security`, `auth`. Every requirement is checked by machine, except ones marked 👤 (`--require "text"` adds your own), which a person has to judge and which never count as proven. If someone re-approves a contract that asks for less (a requirement removed, a check deleted, scope widened), `receipts approve` lists exactly what got weaker and asks for confirmation, and in CI a branch that weakens the contract is flagged. [How it works](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/definition-of-done.md).

## Smart Verify (v0.8)

Agents verify many times per task. `receipts verify --smart` (or `receipts init --smart` for the whole task, hooks included) reuses a pass when every input is byte-for-byte identical, and for pytest runs the tests affected by the change first, so a broken attempt fails in seconds. The full suite still runs before anything is VERIFIED, failures are never reused, the stored results are tamper-evident and outside the repo, and CI always runs fresh.

On a synthetic agent loop it cut total verification time by 38.7% with zero outcome differences: 83% faster on failing attempts and 97% on re-checks, but 31% slower on the correct fix, which runs the affected tests and then the full suite. [Details, benchmark and limits](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/smart-verify.md).

## Are the agent's tests real? (v0.10)

When an agent writes the tests, "tests pass" can mean nothing. Every receipt now flags tests the agent added or changed that are skipped, `.only`, vacuous (`assert True`), empty, or weaker than before. With `--dod bugfix`, the new regression test must **fail on the original code**: Receipts rebuilds the original files in a temporary folder and runs it there. `receipts verify --mutate 10` plants small bugs in the changed lines (in a copy) and reports how many your tests catch.

On TestBench (6 bug-fix tasks × 7 agent behaviours), fake regression tests caught went from 6/30 with v0.9 to 24/30, with no honest work blocked. A hardcoded answer still gets past; hidden tests catch it (30/30). [Details](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/test-engine.md).

## Checkpoints and recovery (v0.9)

Every VERIFIED receipt now saves a signed checkpoint of the exact files, outside the repo. When an agent makes things worse, roll back; when a task moves to another agent or a person, hand it over with facts instead of a summary:

```bash
receipts checkpoint -m "parser done"   # save the current state any time
receipts checkpoints                   # list them (✅ = a receipt proved exactly these files)
receipts resume verified               # handoff brief: what's proven, what's left, the rules
receipts restore verified              # roll back; the current state is saved first, so it's undoable
```

Restore checks every byte against its recorded hash before writing anything, refuses if the contract changed, and never touches git-ignored files. When the Claude Code hook gives up after 3 failed attempts, it saves a checkpoint and points to the brief. [Details](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/checkpoints.md).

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

## Outcomes and integrity (v0.6)

Every receipt now has an `outcome`: **VERIFIED**, **FAILED**, **UNVERIFIED** (strict mode, unbacked claims), **INCOMPLETE** (evidence missing or untrustworthy), **TAMPERED** or **BLOCKED**. Missing evidence is never reported as success. Checks that modify your files are caught, `--isolated` runs checks in a temporary copy, `receipts check` flags receipts that are stale because files changed since, secrets are redacted from receipts, and `receipts key` prints the key to pin your signer. Exit codes are unchanged. [Details, mapping from old verdicts, and assurance levels](https://github.com/aichallenge20m-ui/receipts/blob/main/docs/verification-integrity.md).

## Honest limits

- Receipts is only as strong as its checks. A test that always passes proves nothing; hidden tests help.
- Claims are matched with keyword rules (English). On real agent data, checking words caught under 1% of false "done"s, while checking state caught 91%, so Receipts treats state checks as the real judge and claims as a summary.
- Scope Guard blocks shell commands that touch `~/.receipts`, but a determined agent with unrestricted shell access could still find a way. CI mode, where the contract comes from the base branch, is the tamper-proof option.
- In CI, existing tests are protected by default. If people legitimately edit tests, set `scope.protected` in `receipts.contract.json` to fit.
- **Receipts for Agents** is proven on a demo and a replay of 800 real tau2-bench runs (53% of failed runs stopped before a bad write, 8.2% of successful runs blocked). A replay can't show whether the agent then recovers; that needs live runs.
- The synthetic benchmark is self-built; the tau2-bench analysis uses public data with tau2's own ground truth.

## Roadmap

- **Auto hidden tests:** generate hidden tests automatically, so the 100% result needs no extra work
- **Live benchmark for Receipts for Agents:** real agents on tau2-bench, with and without the SDK
- **LiarBench-Real:** human-labelled Claude Code, Cursor and Codex sessions, compared against an LLM judge, dunnit and AgentLiar
- **Team dashboard:** false-"done" rate per agent and per repo
- **Receipts for Reports:** recompute and verify every number in AI-written reports from the source data

Have an idea? Open an issue. Canary Receipts started as a comment and shipped the same day.

MIT © Ryze Technologies
