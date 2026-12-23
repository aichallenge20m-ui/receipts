# Smart Verify (v0.8)

Agents call `receipts verify` many times per task: after every attempt, on every Stop-hook retry, and again when a person checks. Smart Verify cuts the time spent re-running checks, and it can't turn a failure into a pass.

```bash
receipts verify --smart              # this run
receipts init --task "..." --smart   # every verification of this task, hooks included
```

It is off by default. Without `--smart` (or `"smart": true` in the contract), verification behaves exactly as in 0.7.

## 1. Reusing a pass for identical inputs

When a check passes, Receipts stores the result under a key made from everything that can change it:

- the check itself (name, command, expected exit code, timeout)
- the hash of its input files: every candidate file, unless the check lists `inputs`
- the hidden-test folder, for `{holdout}` checks
- the toolchain: Python version, platform, and the resolved binary of the command (path, size, modified time)
- environment variables: `PYTHONPATH`, `NODE_ENV`, `CI`, `VIRTUAL_ENV`, `GOFLAGS`, `RUSTFLAGS` (override per check with `"env": [...]`)

If a later verification has the same key, the stored pass is reused. The receipt shows it as `♻️ reused`, with the time it originally passed, and sets `"evidence": "partly reused"`. Anything different, even a single byte in one file, re-runs the check.

Safety rules:

- Only clean passes are stored. Failures always re-run.
- Nothing is stored if a check changed the candidate files, or if the contract was tampered with.
- The store is outside the repo (`~/.receipts/cache/`). Every entry carries an HMAC made with this machine's key, so an entry that an agent writes or edits fails its integrity check, is ignored and is noted in the receipt.
- Reuse is off in CI mode (`--base`): CI always runs fresh.
- `receipts cache clear` empties the store for this repo.

### Narrowing the inputs

By default any change, even to the README, re-runs everything. If you know what a check depends on, list it:

```json
{"name": "tests", "run": "python3 -m pytest -q", "inputs": ["**/*.py", "pyproject.toml"]}
```

Get this right: a check reused on the wrong inputs can miss a change it should have seen. Leave `inputs` out when unsure.

## 2. Failing fast on the affected tests

For plain pytest checks, Receipts reads the imports of every Python file and finds the test files that import a changed module, directly or through other modules. Those tests run first, with `-x`:

- **They fail:** the check fails right away, and the full suite is skipped. The receipt shows `⚡ failed on the N affected test file(s); full suite skipped`.
- **They pass:** the full suite runs anyway (or is reused) before anything can be VERIFIED.

Nothing is skipped when the impact can't be worked out: a non-Python file changed, `conftest.py` changed, a file was deleted, a file can't be parsed, or no test imports the change. The receipt notes why the full suite ran.

Fail-fast only applies to plain pytest commands (`pytest -q`, `python3 -m pytest -q --tb=short`). Commands that name paths, use `-k`/`-m` and similar options, or chain shell commands always run in full, because adding test files there could run tests the check itself wouldn't.

### Other languages (0.13)

| Check | What runs first |
|---|---|
| `go test ./...` | the packages that import a changed package inside your module (from `go.mod`), with `-failfast` |
| `node --test` (or `npm test` running it) | the test files that `require`/`import` a changed file, directly or indirectly, by relative path |
| `npx jest` (or `npm test`) | `jest --findRelatedTests <changed files> --bail`: Jest works out the related tests itself |
| `npx vitest run` | `vitest related --run <changed files> --bail=1` |
| `cargo test` | nothing: Rust compiles the whole crate anyway, so the full run is the fast path |

The same rules apply everywhere: a deleted file, a non-source file (`package.json`, `go.mod`, a config) or more than half the tests affected means a full run directly, and the full suite always runs before VERIFIED.

### Why it's still off by default

Turning Smart Verify on for everyone needs evidence that it's faster on real projects and never wrong. So far it has been measured on one real repository (below), and that measurement found a flaw that made it slower. It stays opt-in until more real-repo measurements, in more than one language, show it's safe and worth it.

## Measured savings

`python3 bench/smart_bench.py` replays a typical agent loop on a synthetic project (12 modules, one test file each, 0.4 s per test), 3 episodes, each step run plain and with `--smart` from the same state. Results are in `bench/smart_results.json`:

| Step | Plain | Smart | Saved | Outcome (both) |
|---|---|---|---|---|
| First attempt breaks the module | 16.1 s | 2.8 s | 82.7% | FAILED |
| Second wrong attempt | 15.9 s | 2.7 s | 82.9% | FAILED |
| Correct fix | 15.9 s | 20.8 s | −30.8% | VERIFIED |
| Verify again, nothing changed | 16.0 s | 0.5 s | 97.0% | VERIFIED |
| README edit after the fix | 15.9 s | 16.0 s | −0.1% | VERIFIED |
| Change breaks another module via import | 15.9 s | 16.0 s | −0.2% | FAILED |
| **Total** | **95.8 s** | **58.7 s** | **38.7%** | **0 outcome differences** |

What this shows, and what it doesn't:

- The big savings come from failing attempts and repeated verifications, which are most of an agent's loop.
- A correct fix costs more: the affected tests run, then the full suite. That's the price of never calling a partial run VERIFIED.
- The README edit gains nothing, because the default inputs are the whole tree. With `inputs` set it would be reused.
- The last step runs in full because the task's changes include a non-Python file (the README), so impact isn't worked out.
- This is a synthetic project with uniform test times. Savings on a real suite depend on how many of its tests the change touches. Real-repo measurements are still to come.

## Measured on a real codebase: the Receipts repo itself

The same steps on this repository (14 test files, 297 tests, about 3 minutes; check `python3 -m pytest -q -x`), 23 Dec 2026:

| Step | Plain | Smart (v0.12.0) | Smart (v0.12.1) |
|---|---|---|---|
| Broken attempt (bug in `receipts/dod.py`) | 26.7 s | 19.4 s (fail-fast) | full run, ≈ plain |
| Correct fix | 177.1 s | **302.0 s** | **160 s** (full run directly) |
| Verify again, nothing changed | 158.3 s | **0.3 s** (reused) | 0.3 s |

What it showed:
- **Reuse is the big win on a real repo:** re-checking unchanged work went from 2.6 minutes to under a second.
- **Fail-fast had a real flaw, now fixed.** `dod.py` is imported by 9 of the 14 test files, so "run the affected tests first" ran most of the suite and then all of it again, making a passing run 70% slower. Since v0.12.1, when more than half the test files are affected, Receipts runs the full suite directly.
- With `pytest -x`, a plain run already stops at the first failure, so fail-fast saves less (26.7 s → 19.4 s) than on suites without `-x`.

## Limits

- A check that depends on things outside the key (the network, the clock, a database, files outside the repo) can pass once and fail later with the same inputs. Smart Verify would reuse the earlier pass. Leave such checks without `--smart`, or add what they depend on to `inputs` and `env`.
- Impact analysis reads Python imports, Go imports inside the module and relative JavaScript imports; Jest and Vitest use their own. Dynamic imports (`importlib`, plugins) aren't seen, but the full suite still runs before VERIFIED, so this can only make fail-fast miss a chance to stop early. It can never produce a wrong pass.
- An agent with unrestricted shell access and the machine's HMAC key could forge a stored entry. Scope Guard blocks shell access to `~/.receipts`, and CI never reuses.
