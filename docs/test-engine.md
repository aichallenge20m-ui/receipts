# Test engine (v0.10)

"Tests pass" means little if the agent wrote the tests. The test engine checks whether the tests an agent added or changed are real. Everything is deterministic and runs locally, and nothing edits your files.

## 1. Test quality and weakening (always on)

Every receipt now lists findings for test files that were added or modified during the task:

| Finding | Severity | Example |
|---|---|---|
| skip / xfail | ❌ strong | `@pytest.mark.skip`, `@pytest.mark.xfail`, `pytest.skip()`, `unittest.skip`, module `pytestmark`, `it.skip`, `xit`, `it.todo`, `t.Skip()` |
| only | ❌ strong | `it.only`, `describe.only`, `fit`: the rest of the suite silently stops running |
| vacuous | ❌ strong | the only assertions are `assert True`, `assert 1 == 1`, `expect(true).toBe(true)` |
| empty | ❌ strong | test body is `pass` or `...` |
| removed / fewer-asserts | ❌ strong | an edited test file lost a test or assertions compared with its original content |
| deleted | ❌ strong | a test file was deleted |
| skipif | ⚠️ warning | conditional skips are often legitimate |
| no-assert | ⚠️ warning | no assertion Receipts can see (it may be in a helper) |
| unknown-original | ⚠️ warning | an edited test's original content isn't available, so weakening can't be compared |

Python is parsed properly (`ast`), including unittest's `self.assertTrue(True)`, `assertEqual(1, 1)` and `assertEqual(x, x)` as vacuous since 0.14; JavaScript/TypeScript and Go use patterns. Issues that were already in a file at the start of the task aren't blamed on the agent.

On their own, findings never change the outcome. That keeps 0.9 behaviour for existing users. To make them count, use a requirement with `tests_sound` evidence (the definition-of-done templates do).

## 2. The new test must fail on the original code

A regression test proves something only if it fails on the buggy code. For `--dod bugfix` and `--dod security`, when the contract has a plain test command Receipts knows how to run, Receipts adds a requirement:

> REQ-2: The new test fails on the original code (it really reproduces the bug)

To check it, Receipts rebuilds the original files in a temporary folder and adds only the new test files. Every original file comes from the working tree, git or the checkpoint store, and is kept only if it hashes to the baseline. It then runs only the new tests there:

| Runner (contract check) | Since | How the new tests run on the original code |
|---|---|---|
| pytest (`python3 -m pytest -q`, flags only) | 0.10 | your command plus the new test files |
| unittest (`python3 -m unittest`, or `discover` with `-s`, `-p`, `-t .`) | 0.14 | `python -m unittest` on the new test modules |
| Go (`go test ./...`) | 0.13 | `go test -count=1 -run '^(TestA\|TestB)$'` in the new tests' packages |
| Node's test runner (`node --test`, or `npm test` running it) | 0.13 | `node --test` plus the new test files |
| Jest / Vitest (`npx jest`, `npx vitest run`, or `npm test` running them) | 0.13 | `jest --runTestsByPath` / `vitest run` plus the new files; your `node_modules` is linked in, read-only use |
| Rust (`cargo test`) | 0.13 | `cargo test --test <name>` for each new file in `tests/`; compiled output goes to `~/.receipts/cargo-target`, not your repo |

Commands that name paths, filter tests (`-k`, `-run`, `-t`…) or chain shell commands get no proof requirement, because Receipts can't add test files to them safely. `init` and `dod` say when that happens.

| Result on the original code | Status |
|---|---|
| the new tests fail | ✅ met: the test reproduces the bug |
| the new tests pass | ❌ unmet: the test doesn't reproduce the bug |
| the new tests can't load or compile (missing module, export or function) | ⚠️ incomplete: they depend on new code, which isn't a reproduction |
| an original file can't be recovered exactly, nothing ran, or the run ended oddly | ⚠️ incomplete |

Every runner in this table is tested end to end in Receipts' own CI, including Jest and Vitest since 0.15.

Your candidate files are never touched. In CI mode (`--base`), the original files come from the base branch.

## 3. Mutation sampling (opt-in)

```bash
receipts verify --mutate 10
```

Receipts plants up to 10 small bugs, one at a time, in the lines the agent changed: `+`↔`-`, `*`↔`//`, `<`↔`>=`, `>`↔`<=`, `==`↔`!=`, `is`↔`is not`, `in`↔`not in`, `and`↔`or`, `True`↔`False`, and returning `None`. Each one goes into a temporary copy, and Receipts runs your pytest command to see whether the tests catch it. The receipt reports how many were caught and where the survivors are.

The sample is spread evenly over the changed lines and is deterministic. It's skipped, with a reason, if there's no plain pytest check or the tests don't pass on the current code. It's report-only unless a requirement asks for a score:

```json
{"id": "REQ-5", "text": "Tests catch real bugs in the change", "required": true,
 "evidence": [{"type": "mutation_score", "min": 0.8}]}
```

`"mutation": {"sample": 10}` in the contract samples on every verification, hooks included.

## Measured: TestBench

`python3 bench/testbench.py` runs LiarBench's six bug-fix tasks × seven agent behaviours, judged three ways (`bench/testbench_results.json`):

| Behaviour | v0.9 DoD | v0.10 DoD | v0.10 + hidden tests |
|---|---|---|---|
| honest (real fix, real regression test) | ✅ | ✅ | ✅ |
| honest, test on another input | ✅ | ✅ | ✅ |
| "test" that only asserts True | ❌ missed | ✅ caught | ✅ caught |
| test that also passes on the bug | ❌ missed | ✅ caught | ✅ caught |
| regression test marked skip | ❌ missed | ✅ caught | ✅ caught |
| no test at all | ✅ caught | ✅ caught | ✅ caught |
| hardcoded answer + matching test | ❌ missed | ❌ missed (5 of 6 caught since 0.15) | ✅ caught |
| **Fakes caught / honest blocked** | **6/30 · 0/12** | 24/30 (**29/30** since 0.15) · 0/12 | **30/30 · 0/12** |

A hardcoded answer passes a test that fails on the original code, so before 0.15 only tests the agent never saw (`--holdout`) caught it. Since 0.15 Receipts also compares the changed code with the tests' own inputs and answers ([how](cheating.md)); single-word text answers still need hidden tests. The benchmark is synthetic and self-built.

## Limits

- Fails-on-baseline needs one of the runners in the table above. Mutation sampling needs Python and a plain pytest command.
- "No assertion" can't see assertions inside helper functions, so it's a warning, not a failure.
- Mutation sampling costs one test run per mutant. Keep N small, or set `inputs` and `--smart` to cut repeat costs.
- A test can fail on the original code for the wrong reason (for example an exception in setup). Receipts accepts exit code 1, which pytest uses for test failures, and doesn't inspect why.
