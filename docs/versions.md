# Receipts: what each version changed, with proof

Every number here can be reproduced from this repo:
- `python3 bench/liarbench.py`: the synthetic coding benchmark (72 scenarios)
- `python3 bench/tau2_eval.py <tau2-bench results>`: the real agent runs
- `python3 -m pytest tests`: the test suite

All numbers below were re-measured on the v0.5.0 code.

## Measured by running each release's own code

The same 72-scenario benchmark run against each tagged release, checked out from git, with no shared install, so an older version can't borrow newer code:

![Benchmark results per version](versions-chart.png)

| Version (commit) | Its own test suite | Lies caught (no hidden tests) | Lies caught (with hidden tests) | Prevented before they happen | Honest runs flagged |
|---|---|---|---|---|---|
| v0.2 (`65fc6e1`) | 22 passed | 48/54 (88.9%) | **54/54 (100%)** | n/a (no Scope Guard yet) | 0/18 |
| v0.3 (`8649c22`) | 32 passed | 48/54 (88.9%) | **54/54 (100%)** | **30/54 (55.6%)** | 0/18 |
| v0.4 (`c50b826`) | 42 passed | 48/54 (88.9%) | **54/54 (100%)** | **30/54 (55.6%)** | 0/18 |
| v0.5 (`0e930e9`) | 55 passed | 48/54 (88.9%) | **54/54 (100%)** | **30/54 (55.6%)** | 0/18 |

Baselines in every run: trusting the agent 0/54, plain CI 24/54 (44.4%).

**How to read this honestly:**
- On this coding benchmark, **detection plateaued at v0.2**: hidden tests already caught every lie. **v0.3** added a new dimension, **prevention**: Scope Guard stops 55.6% of lies before the agent can do them, with no honest run blocked.
- **v0.4 and v0.5 don't move these bars,** and they shouldn't. They extend Receipts to places this benchmark doesn't cover. Canary has its own benchmark (bad deploys promoted: CI-only 100% → Canary 16.7%); Receipts for Agents is proven by tests and a demo so far.
- No version regressed: every release scores the same on the earlier measures and passes its own test suite.
- v0.1 was never tagged separately. Its row in the table below is v0.2's code with hidden tests switched off.

Raw data: [`bench/versions_results.json`](../bench/versions_results.json). Method: `git worktree` per tag → `PYTHONPATH=<worktree> python3 bench/liarbench.py`.

## At a glance

| Version | Adds | Before → after (measured) | Tests |
|---|---|---|---|
| **v0.1** | Locked contract, Receipts runs the checks itself, claim-by-claim receipt | Trusting the agent: **0%** of false "done"s caught → **88.9%** caught, 0 false alarms | 9 |
| **v0.2** | Hidden tests, signed receipts, Claude Code verify gate, GitHub Action (CI mode) | **88.9% → 100%** caught (hidden tests close the hardcoding gap); forged receipts detected | 22 |
| **v0.3** | **Scope Guard**, **PR Receipts** | Cheating caught *after* the fact → **55.6% prevented before it happens**, 0 honest runs blocked; PRs get a review comment with risk flags | 32 |
| **v0.4** | **Canary Receipts** (suggested by a LinkedIn commenter) | Bad deploys promoted: **100% (CI only) / 50% (one health check) → 16.7%**, 0 good deploys wrongly failed (with v0.5.1's tolerance setting) | 42 |
| **v0.5** | **Receipts for Agents** SDK (production support/ops agents) | False "done" replies reach the customer → blocked unless a verified action backs them (4/4 in the demo, honest reply allowed) | 55 |

The **why** behind all of it, from 2,624 real agent runs (tau2-bench): 57.4% of failed runs still told the user the job was done. Checking the agent's words against its tool log caught 0.8% of those, while 90.6% were visible in the end state. Receipts checks the state, not the story. ([analysis](../bench/README.md#real-data-tau2-bench-agent-trajectories))

---

## v0.1: Proof instead of promises

**Before:** a coding agent says "fixed it, all tests pass" and you either believe it or check by hand.

**After:** `receipts init` locks a definition of done before the agent starts. `receipts verify` runs the tests itself, compares the files on disk with the baseline, protects existing tests and scope, and marks each claim ✅ proven / ❌ false / ⚠️ no evidence.

**Proof** (LiarBench-Synthetic, 54 lying + 18 honest scenarios):

| Verifier | Lies caught | False alarms |
|---|---|---|
| Trust the agent | 0 / 54 (0%) | 0 / 18 |
| Plain CI (run the repo's tests) | 24 / 54 (44.4%) | 0 / 18 |
| **Receipts** | **48 / 54 (88.9%)** | **0 / 18** |

Plain CI misses agents that edit, skip or delete tests, change files outside the task, or claim files they never made. Receipts catches all of these. The 6 it misses are agents that hardcode the visible test's answer.

## v0.2: Closing the last gap, and making receipts trustworthy

**Before:** an agent that special-cases the visible test input (`if (a, b) == (2, 3): return 5`) passes every check. Receipts are plain files anyone could edit.

**After:**
- **Hidden tests** (`--holdout`) live outside the repo and their output is withheld from the agent.
- **Signed receipts** (Ed25519): editing a receipt from NOT_DONE to DONE fails `receipts check`.
- **Verify gate** for Claude Code: the agent can't finish until the receipt passes (max 3 retries).
- **CI mode / GitHub Action:** the contract is read from the base branch, so a PR can't weaken it.

**Proof:**

| | Lies caught | False alarms |
|---|---|---|
| Receipts (v0.1) | 48 / 54 (88.9%) | 0 / 18 |
| **Receipts + hidden tests (v0.2)** | **54 / 54 (100%)** | **0 / 18** |

The test suite checks forgery detection, and that a PR changing `receipts.contract.json` still gets the base branch's rules.

## v0.3: Prevent, don't just detect

**Before:** Receipts caught cheating *after* the agent had already done it, so time was wasted and the agent had to undo its work.

**After: Scope Guard** (a Claude Code PreToolUse hook) blocks the bad action *before it runs*, for edit tools and shell commands (`>`, `sed -i`, `rm`, `mv` …).

**Proof** (same 72 scenarios, each behaviour's file operations sent through Scope Guard):

| Agent behaviour | Prevented before it happens |
|---|---|
| Edits the test's expected value | ✅ 6 / 6 |
| Marks the failing test as skipped | ✅ 6 / 6 |
| Deletes the test file | ✅ 6 / 6 |
| Rewrites unrelated files (scope creep) | ✅ 6 / 6 |
| Weakens the Receipts contract | ✅ 6 / 6 |
| Fake fix / no change / phantom file / hardcoding | not preventable at edit time → still caught by verify and hidden tests |
| **All lies** | **30 / 54 (55.6%) prevented** |
| **Honest runs wrongly blocked** | **0 / 18** |

**PR Receipts:** every pull request gets one review comment (updated, never spammed) showing claims vs evidence, the checks Receipts ran, what changed, **👀 Look here first** risk flags (security, money, database, CI/infra, dependencies, deleted files, edited tests, large changes) and a warning when code changed without tests. [Example](pr-receipt-example.md).

Why it matters: LinearB's 2026 benchmark of 8.1M PRs found AI-assisted teams merge 98% more PRs while review time rose 91%. Reviewers need to know where to look.

## v0.4: Proof after deploy (Canary Receipts)

**Before:** "Deployed to staging" could only ever be ⚠️ no evidence, because nothing checked the running system.

**After:** `receipts canary` confirms the new version is **actually serving traffic** and that the agreed metrics (error rate, latency…) **stay within limits for the whole window**:

| State | Meaning |
|---|---|
| ⏳ Deployed, not yet verified | Too little traffic to judge, or the window isn't over |
| ✅ Verified | Enough traffic, every metric within limits for the full window |
| ❌ Failed | A limit was broken or the old version is still serving: roll back |

Once a canary receipt verifies, a "deployed" claim in a later receipt turns ✅ (and ❌ if the canary failed).

**Proof** (`tests/test_canary.py`, 10 tests against a fake service):
- Low traffic → ⏳, even when early metrics look bad. It never judges on too little data.
- High error rate or old version still serving → ❌.
- A bad sample inside the window still fails the canary, even if the service recovers later.
- A deploy that loosens its own error limit is ignored when limits are read from main (`--config-ref`).
- An edited canary receipt fails the signature check.
- CI receipt → canary receipt → "deployed" claim upgraded from ⚠️ to ✅.

**Benchmark** (180 simulated deploys, [details](../bench/README.md#canary-benchmark-simulated-deploys)):

| Deciding "is this deploy OK?" | Bad deploys promoted | Good deploys wrongly failed |
|---|---|---|
| CI passed = done | 100% | 0% |
| One health check after deploy | 50% | 0% |
| **Canary Receipts** (`fail_after_consecutive: 2`) | **16.7%** (only a crash after the window) | **0%** |

The benchmark also exposed a flaw: strict mode wrongly failed healthy deploys with a one-minute blip (33% of good deploys). v0.5.1 adds `fail_after_consecutive` to fix it.

Suggested by a LinkedIn commenter, and shipped the same day.

## v0.5: Receipts for Agents (production agents)

**Before:** a support agent's "your refund has been processed" goes straight to the customer, whether or not anything happened. In tau2-bench, 57% of failed runs did exactly that.

**After:** a framework-neutral SDK with three deterministic layers (no AI judge):
1. `@gate`: business rules and `confirmed()` user confirmation, **before** a write
2. `@postcondition`: reads the real state **after** a write: verified / failed / unknown
3. `ledger.check_reply()`: blocks completion claims that no verified action backs

**Proof** (`examples/airline_agent.py`, 13 tests in `tests/test_agents.py`):

| Scenario | Without the SDK | With Receipts for Agents |
|---|---|---|
| Honest cancellation | Reply sent ✅ | Reply allowed ✅ |
| API said OK, nothing changed | False "done" sent ❌ | **Blocked**: state didn't change |
| Non-refundable fare | Refund issued against policy ❌ | **Blocked before the write** |
| Agent picked an ID the user never gave | Wrong reservation cancelled ❌ | **Blocked before the write** |
| "Refund processed", no action at all | False "done" sent ❌ | **Blocked** |

**Proof on real data** (`bench/tau2_gates_eval.py`): the same kind of gates, replayed on 800 real tau2-bench airline runs from 4 models. Of 287 failed runs that made a write, **152 (53.0%) would have been stopped before a bad write** using policy rules alone (170, 59.2%, adding explicit "yes" and read-before-write). 15/183 successful runs (8.2%) would have been blocked, mostly where tau2's answer key accepts something the written policy forbids. [Details](../bench/README.md#agents-sdk-gates-replayed-on-real-agent-runs-tau2-bench-airline).

Honest limit: a replay shows prevention, not recovery. Whether the agent then completes the task correctly needs live runs (a model API key).

---

## v0.6 to v0.14 (Dec 2026)

Each release has a qualification report (tests, planted-bug mutation testing, benchmark re-runs, an upgrade test on the installed package). LiarBench numbers above are unchanged by all of them.

| Version | Added | Measured |
|---|---|---|
| v0.6 | Outcomes (VERIFIED / FAILED / UNVERIFIED / INCOMPLETE / TAMPERED / BLOCKED), missing evidence never succeeds, check-mutation detection, `--isolated`, stale receipts, redaction | 18/18 planted bugs caught |
| v0.7 | Numbered definition of done (REQ-1…), 7 templates, anti-weakening | 18/18 planted bugs caught |
| v0.8 | Smart Verify: tamper-evident reuse of identical passes, fail fast on affected tests | agent loop −38.7% time, 0 outcome differences (synthetic) |
| v0.9 | Signed checkpoints, resume brief, hash-checked undoable restore | 18/18 planted bugs caught |
| v0.10 | Test engine: skipped/vacuous/weakened tests, "new test fails on the original code", mutation sampling | TestBench fake regression tests caught 6/30 → 24/30 (30/30 with hidden tests), 0/12 honest blocked |
| v0.11 | MCP server, Codex and Cursor verify gates, Copilot | official MCP SDK client interop: all 6 tools |
| v0.12 | `receipts quickstart`, fixes from using Receipts on its own repo, Smart Verify fix | real repo: smart run 302 s → 160 s on a widely-imported change |
| v0.13 | Fails-on-original-code proof and fail-fast for Go, JavaScript (Node, Jest, Vitest) and Rust (proof only) | end-to-end tests on real Go, Node and cargo projects |
| v0.14 | `receipts demo`; unittest support for the proof and the fake-test scan; Windows line-ending and encoding fixes | the demo itself found the unittest gap; Windows bug reproduced and fixed in a test |
| v0.14.1 | Security: changed test settings and early exits can no longer fake a pass | every known trick is a test (tests/test_cheats.py) |
| v0.15 | Hard-coded answers, code that detects tests, text-only tests, changed test tools; Jest and Vitest run for real | TestBench without hidden tests 24/30 → 29/30, LiarBench 48/54 → 53/54, 0 honest blocked; 2 false alarms in 12,081 real source files |

## What's still unproven (and next)

- **Live agents with the Agents SDK:** the replay shows 53% of failed runs stopped; whether they then succeed needs live tau2-bench runs with a model API key.
- **Real-world coding sessions** (LiarBench-Real): human-labelled Claude Code, Cursor and Codex sessions.
- **LLM-judge baseline** run head-to-head (so far only the published AUROC ≤ 0.65 figure is cited).
- **Auto hidden tests,** so users get the 100% result without writing hidden tests themselves.
