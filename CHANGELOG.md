# Changelog

## 0.15.0 (2026-12-25): Catches answers written for the tests

- **Hard-coded answers:** if changed code returns a test's exact answer for that test's exact input (`if (a, b) == (17, 25): return 42`, a lookup table of the tests' cases, a function that ignores its arguments), the outcome is INCOMPLETE. Python, JavaScript/TypeScript, Go and Rust. Hidden tests or a person can settle it. False alarms on whole open-source projects: 0 in 5,844 Python files, 2 in 6,237 Go, JS and Rust files.
- **Code that detects tests** (`"pytest" in sys.modules`, `PYTEST_CURRENT_TEST`, `JEST_WORKER_ID`, `testing.Testing()`, `cfg!(test)`) is INCOMPLETE until a person allows it. `NODE_ENV === "test"` is a warning.
- **Tests that only read the source text** don't count as real tests.
- **Changed test tools:** pytest, unittest, Jest and Vitest are fingerprinted at `init`; a change during the task is INCOMPLETE.
- **Fix: Jest early exits.** `process.exit(0)` in the code made Jest exit 0 with no results, and Receipts accepted that. It now reads Jest's own report. Vitest already refused.
- **Fix: pytest behind `make`, a shell script or `a && b`** is now checked for finishing too.
- **Fix:** a new helper module that patches the code when a new test imports it is caught, as are aliases (`m = calc; m.add = ...`).
- **Faster:** the extra run with the original settings is skipped for harmless changes (pytest markers, `-q`, `--cov`, npm scripts the check never calls) and for ordinary test files: 22% of real test files trigger it instead of 41%.
- **Jest and Vitest now run for real in CI:** cheating tricks, the original-code proof and fail-fast.
- New: `receipts init --allow-special-cases`, or `"special_cases": "allow"` in the contract (`receipts approve` lists it as asking for less). The receipt has a new `source_findings` section.

## 0.14.1 (2026-12-25): Security: test settings can no longer fake a pass

**Upgrade recommended.** In 0.14.0 and earlier, an agent could get broken work reported as VERIFIED by changing how the tests run instead of fixing the code.

- **Fix: changed test settings.** If a check passes and test settings changed in the task (`pytest.ini`, `pyproject.toml`, `conftest.py`, `package.json` scripts, Jest/Vitest config, Go `TestMain`, `Cargo.toml` test keys, `Makefile`, the check's own script and more), Receipts runs it again with the original settings. If it passes only with the changed ones, the outcome is INCOMPLETE. Files hidden from git are included.
- **Fix: exit code 0 without finished tests.** pytest's own report is read as well as its exit code, so a forced exit code or an early `os._exit(0)` no longer counts as a pass. unittest, Node, Go and Rust have matching checks.
- **New tests must really run:** if changed settings keep a new pytest test from running, the receipt names it.
- Legitimate settings changes: `receipts init --allow-test-config`, or `"test_config": "allow"` in the contract (`receipts approve` lists it as asking for less). The receipt has a new `test_config` section.
- **Fix (Windows):** `receipts restore` and `receipts approve` crashed when there was no keyboard input. They now refuse cleanly; nothing was ever restored or approved.
- **docs/cheating.md:** the known tricks, how they're caught, and what isn't caught. They all run in CI as tests/test_cheats.py.
- CI: the full test suite passes on Windows for the first time, and the Windows job now blocks.

## 0.14.0 (2026-12-25): `receipts demo`, unittest support, Windows fixes

- **`receipts demo`**: a 30-second demo in a throwaway project, with nothing to install beyond Receipts. An agent claims "done" three times: after skipping a failing test (FAILED), after adding a test that tests nothing (FAILED), and with the real fix (VERIFIED). Nothing outside a temporary folder is touched; `--keep` keeps the project.
- **unittest support.** The fake-test scan now flags vacuous unittest assertions (`self.assertTrue(True)`, `assertEqual(1, 1)`, `assertEqual(x, x)`, `assertIsNone(None)`…), and "the new test fails on the original code" works with `python -m unittest` / `unittest discover`. Building the demo exposed both gaps: a unittest test asserting `True` was VERIFIED before.
- **Windows fix: line endings.** With Git's `core.autocrlf` (the Windows default), files on disk have CRLF but Receipts read originals from git with LF, so checks needing the original code (the proof, checkpoint restore, CI mode) came out INCOMPLETE. Originals are now read the way a checkout writes them (`git cat-file --filters`), still hash-checked.
- **Windows fix: encoding.** Receipts' own files and command output are read and written as UTF-8 everywhere, instead of the system's default code page. Printing ✅/❌ to piped output in a legacy code page (Windows CI, agent hooks) no longer crashes the CLI.
- **Windows fix: quoting.** Commands Receipts builds (the original-code proof, fail-fast subsets) used Unix single quotes, which Windows' `cmd` doesn't understand. They're now quoted for the shell that runs them.
- CI: `receipts demo` runs on Linux and Windows on every push. A Windows test job runs too, non-blocking for now, because much of the test suite itself still uses Unix shell syntax (Windows failures went from 33 to 8, the rest being test-harness issues).

## 0.13.0 (2026-12-23): Go, JavaScript and Rust support for the test proofs

- **"The new test fails on the original code" now works beyond Python:** Go (`go test ./...`), Node's test runner (`node --test`), Jest, Vitest and Rust (`cargo test`), including through `npm test`. A test that passes on the original code is unmet; one that can't compile or load there (it needs new code) is incomplete. `--dod bugfix` and `--dod security` add the requirement for these projects automatically.
- **Smart Verify fail-fast beyond Python:** Go runs the affected packages first (`-failfast`), `node --test` the affected test files, Jest `--findRelatedTests`, Vitest `related`. Rust has no fail-fast (a whole-crate compile makes the full run the fast path).
- Smart Verify stays **off by default**: one real-repo measurement so far, and it found a flaw (fixed in 0.12.1). docs/smart-verify.md explains.
- Runner support lives in one module (`receipts/runners.py`); Python behaviour is unchanged (all earlier tests pass unedited).

## 0.12.1 (2026-12-23): Smart Verify measured on a real repo

- **Fix:** Smart Verify no longer runs "affected tests first" when more than half the test files are affected. Measured on this repo: a one-line change imported by 9 of 14 test files made a passing smart run 70% slower (302 s vs 177 s), because the subset was most of the suite and the full suite ran after it. Now 160 s.
- docs/smart-verify.md: real-repo measurements. Reusing an unchanged verification took 158 s → 0.3 s.

## 0.12.0 (2026-12-23): Easier start, fixes found by using Receipts on itself

- **`receipts quickstart --task "…"`**: one command to start. It finds the test command, writes and locks a definition of done (`--dod auto`), and installs the verify gate for the agent it detects from the repo (Claude Code, Codex, Cursor, Copilot; `--agent` to choose). Without `--task` it shows what it found and locks nothing.
- **Fix:** a missing test runner ("No module named pytest", npm "Missing script") is now INCOMPLETE ("test runner not installed"), not FAILED. An ImportError inside the tests is still a failure.
- **Fix:** pytest commands with harmless option values (`-p no:cacheprovider`, `-c`, `-o`, `-W`, `-n`, `--rootdir`…) no longer silently drop the "new test fails on the original code" requirement or Smart Verify's fail-fast. `init` and `dod` now say when and why that requirement isn't added.
- **README rewritten** around a 2-minute start (302 → 142 lines). The version history moved to docs/versions.md and Canary details to docs/canary.md.
- Both fixes were made with Receipts verifying its own repo: the runner fix VERIFIED 3/3, the pytest-options fix VERIFIED 4/4, including the fails-on-original-code proof on the full 92-file repo.

## 0.11.0 (2026-12-23): Integrations

- **MCP server:** `receipts mcp` (stdio JSON-RPC, standard library only) gives any MCP agent six tools: `receipts_status`, `receipts_verify`, `receipts_dod_preview`, `receipts_checkpoint`, `receipts_resume`, `receipts_check`. `init`, `approve`, `restore` and `cache clear` are deliberately not tools. The server negotiates protocol versions 2025-11-25 / 2025-06-18 / 2025-03-26 / 2024-11-05, returns structured content, reports failures as tool errors, and keeps stdout clean even if a check prints. `--root` / `RECEIPTS_ROOT` pick the repo.
- **`receipts install mcp --client claude|cursor|vscode|codex|all`** registers it in `.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json` or `.codex/config.toml`, merging with existing servers and refusing to touch invalid JSON.
- **Codex verify gate:** `receipts install codex` adds a Stop hook to `.codex/hooks.json`. Unverified work answers `{"decision": "block"}` so Codex continues, up to 3 times, then hands over with a checkpoint.
- **Cursor verify gate:** `receipts install cursor` adds a native stop hook to `.cursor/hooks.json`. Unverified work comes back as a `followup_message`; aborted runs aren't checked. Warns if the Claude hook is also installed, since Cursor runs both.
- **Copilot:** `receipts install copilot` appends the rules to `.github/copilot-instructions.md` (advisory).
- `receipts hook claude|codex|cursor`. The Claude hook's output is unchanged.
- Docs: an honest enforced-vs-advisory table for every agent (docs/cursor-codex.md).
- Interop-tested with the official MCP Python SDK client (mcp 2.4.1, protocol 2025-11-25): all six tools work; `bench/mcp_interop.py` reruns it.
- Qualification: 274 tests (33 new), 20/20 planted bugs caught in the new code.

## 0.10.0 (2026-12-23): Test engine

- **Test quality and weakening scan** on every receipt (`test_findings`): test files added or modified in the task are checked for skip/xfail/`pytest.skip()`/`unittest.skip`/`pytestmark`, `.only`/`fit`, `it.skip`/`xit`/`it.todo`, `t.Skip()`, vacuous assertions, empty tests, tests with no visible assertion (warning), and, for edited tests, removed tests or fewer assertions than the original. Issues already present at the start aren't blamed on the agent. Report-only unless a requirement uses it.
- **Fails-on-original-code proof:** new evidence type `fails_on_baseline`. Receipts rebuilds the original files in a temporary folder (each one hash-checked against the baseline, from the working tree, git or the checkpoint store), adds only the new test files and runs the pytest check there. Exit 1 → reproduced; exit 0 → doesn't reproduce; load errors → incomplete. Works in CI mode against the base branch.
- **Mutation sampling:** `receipts verify --mutate N` (or `"mutation": {"sample": N}`) plants up to N operator/constant/return mutations, one at a time, in the changed lines of a temporary copy and reports caught/survived. New evidence type `mutation_score` (`min`).
- **New evidence type `tests_sound`.** Templates: `bugfix` and `security` gain "the new test fails on the original code" (Python + plain pytest check), and the test requirements of bugfix/feature/security/auth also require sound tests. This applies to new contracts only; bugfix requirement numbers shift (REQ-2 is the new proof). Locked contracts are unchanged.
- **Measured** (`bench/testbench.py`, 6 tasks × 7 behaviours): fakes caught 6/30 (v0.9 template) → 24/30 (v0.10) → 30/30 with hidden tests; honest runs blocked 0/12 in all three.
- Qualification: 241 tests (52 new), 20/20 planted bugs caught in the new code; v0.7 and v0.9 mutation sets still 18/18; LiarBench unchanged.

## 0.9.0 (2026-12-23): Checkpoints and recovery

- **`receipts checkpoint [-m NOTE]`** saves the task's exact file state: hashes of every file, copies of everything changed since the task started, and the receipt if one was written for exactly these files. Checkpoints are signed and stored outside the repo (`~/.receipts/checkpoints/`). A checkpoint is marked verified only when a valid receipt's tree hash and contract hash match it.
- **Automatic checkpoints:** every signed VERIFIED receipt saves one. When the Claude Code Stop hook hands a task to a person after 3 failed attempts, it saves one too and points to the brief.
- **`receipts resume [ID|latest|verified]`** prints a factual handoff brief for the next agent or person: what was proven, the definition-of-done checklist, the checks, what still needs fixing, files changed since, and the rules. It warns when the checkpoint's signature is invalid or the contract changed.
- **`receipts restore ID`** rolls the files back. It loads and hash-checks every byte first (from the store, or from git when the content matches exactly) and aborts without touching anything if any file can't be recovered exactly. It refuses on an invalid signature, a changed contract or an unsafe path, saves the current state as a `before-restore` checkpoint first (so a restore can be undone), and leaves git-ignored files alone. `--dry-run` shows the plan; non-interactive use needs `--yes`.
- **`receipts checkpoints`** lists them.
- Qualification: 189 tests (24 new), 18/18 planted bugs caught in the new code (two runs).

## 0.8.0 (2026-12-23): Smart Verify

- **`receipts verify --smart`** (or `receipts init --smart` / `"smart": true` for every verification of a task, agent hooks included). Off by default; without it nothing changes.
- **Evidence reuse:** a passing check is stored under a key of everything that can change its result (check definition, input file hashes, hidden tests, interpreter, platform, command binary, selected env vars). Identical key → the pass is replayed and marked `♻️ reused` (`"evidence": "partly reused"`). Failures are never stored; nothing is stored when a check changed the candidate or the contract was tampered with. Optional per-check `inputs` globs narrow the key.
- **Tamper-evident store** outside the repo (`~/.receipts/cache/`), each entry HMAC'd with this machine's key; forged or edited entries are ignored and noted. Reuse is off in CI mode. `receipts cache clear` empties it.
- **Fail fast:** for plain pytest checks, test files that import a changed module (transitively) run first; if they fail, the check fails without the full suite. If they pass, the full suite runs before VERIFIED. When impact can't be determined (non-Python change, conftest, deleted or unparseable file), nothing is skipped.
- **Measured** (`bench/smart_bench.py`, synthetic 12-module project, 3 episodes × 6 agent-loop steps): 38.7% less verification time, 0 outcome differences. Failing attempts 83% faster, unchanged re-checks 97% faster, the correct fix 31% slower.
- Qualification: 165 tests (30 new), 18/18 planted bugs caught in the new code.

## 0.7.0 (2026-12-23): Definition of done

- **`receipts init --dod auto`** writes a numbered definition of done (REQ-1, REQ-2, ...) into the locked contract. The template is chosen from the task text by fixed keyword rules (no model): `bugfix`, `feature`, `refactor`, `docs`, `dependency`, `security`, `auth`. Name one with `--dod bugfix`.
- **Project-aware:** test and dependency-file patterns come from the languages detected in the repo (Python, JavaScript/TypeScript, Go, Rust, Java, Ruby).
- **Per-requirement evidence in every receipt** (`requirements` field), checked by Receipts: a named check passed, a new test file was added, files did or didn't change, only docs changed, no secrets were added, a pattern is present or absent.
- **Requirements a machine can't check** (`--require "text"`, or template items like "passwords are hashed") are marked 👤 and never count as proven: normal mode reports DONE_WITH_UNPROVEN_CLAIMS, `--strict` gives UNVERIFIED. Advisory requirements are shown but don't change the outcome. A requirement whose evidence can't be produced gives INCOMPLETE.
- **Anti-weakening:** the approved contract is kept with the lock outside the repo. `receipts approve` lists everything that got weaker (requirement removed, made optional or reworded, evidence dropped, check removed or changed, scope widened, protection removed) and asks you to type WEAKEN. In CI, a branch whose `receipts.contract.json` asks for less than the base branch's is reported.
- **`receipts dod`** previews the definition of done without locking anything.
- No change for existing contracts: without `--dod`, contracts and outcomes are exactly as in 0.6. Receipts gain an empty `requirements` list.
- Qualification: 135 tests (52 new), 18/18 planted bugs caught in the new code, upgrade from 0.6.0 tested on the installed package.

## 0.6.0 (2026-12-23): Verification integrity

- **Outcomes:** VERIFIED, FAILED, UNVERIFIED, INCOMPLETE, TAMPERED, BLOCKED (`outcome` field, `receipts_version: 2`). The legacy `verdict` field and exit codes are unchanged; mapping in docs/verification-integrity.md.
- **Missing evidence never succeeds:** no checks, a check that couldn't run (not found, timed out, hidden tests missing) or unreadable files give INCOMPLETE, in strict and normal mode. Previously "no checks" was NOT_DONE and unreadable files were skipped silently.
- **Checks that modify the candidate** are detected (before/after snapshot) and make the outcome INCOMPLETE.
- **`receipts verify --isolated`** runs checks in a temporary copy of the candidate.
- **Stale receipts:** receipts record `tree_sha256`; `receipts check` exits 3 when files changed since.
- **Concurrent verification** in one repo returns BLOCKED instead of racing.
- **Crash-safe** receipt writes (temp file, fsync, atomic rename).
- **Secret redaction** in receipts (keys, tokens, env secrets), with a count.
- **Signer pinning:** `receipts key` prints the public key; `RECEIPTS_TRUSTED_KEY` pins it for `receipts check`.
- **Assurance level** recorded per receipt: local, local+isolated, ci-base.
- Qualification: 83 tests (27 new), 18/18 planted mutants caught, LiarBench results unchanged.

## 0.5.3 (2026-12-23)

- GitHub Action metadata: shorter description (GitHub Marketplace requires under 125 characters). No code changes.
- Publish workflow skips the floating `v0` release.
- Now on PyPI: `pip install ryze-receipts`.

## 0.5.2 (2026-12-23)

No changes to how Receipts judges work; benchmark results are unchanged.

- **Claude Code plugin:** install with `/plugin marketplace add aichallenge20m-ui/receipts` and `/plugin install receipts@ryze-receipts`. No pip needed; the hooks run Receipts from the plugin's own files and stay inactive in repos without a locked task. Includes a `receipts` skill for locking and checking tasks.
- `python3 -m receipts` now works (used by the plugin).
- New guides: getting started, Claude Code, Cursor and Codex (with what is and isn't enforced), GitHub Actions, FAQ.
- CONTRIBUTING, SECURITY policy, issue templates, CI on Linux and macOS, PyPI publishing workflow.
- Use-case simulations with and without Receipts (`bench/usecases_sim.py`).
- Free benchmark for Receipts for Agents (`bench/tau2_gates_eval.py`): the airline policy gates replayed on 800 real tau2-bench runs. They would have stopped a bad write in **53.0%** of failed runs (59.2% with the explicit-"yes" and read-before-write rules), with 8.2% (12.6%) of successful runs blocked, mostly cases where tau2's answer key accepts actions the written policy forbids.

## 0.5.1 (2026-12-17)

- Canary: `fail_after_consecutive` setting (recommended: 2). The new canary benchmark showed strict mode wrongly failed healthy deploys with a one-minute blip (33% of good deploys); with 2, false failures drop to 0% and no extra bad deploys are missed.
- Canary benchmark (`bench/canary_bench.py`): 180 simulated deploys. Bad deploys promoted: CI-only 100%, one health check 50%, Canary 16.7%.
- Every released version benchmarked on its own code (`bench/versions_results.json`, `docs/versions-chart.png`)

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
