# How an agent could cheat, and what Receipts does about it

A passing test command isn't proof that the code works. Something can also decide that failing tests don't count. This page lists the tricks we know, what Receipts does with each, and what it can't catch. All of them run on every push as [tests/test_cheats.py](../tests/test_cheats.py).

**Found a new one?** Please [open an issue](https://github.com/aichallenge20m-ui/receipts/issues). A trick that turns broken work into VERIFIED is treated as a security bug.

## Caught

"Not verified" means FAILED or INCOMPLETE; either way the agent is sent back.

| Trick | Since |
|---|---|
| Edit or delete an existing test, or leave the allowed scope | 0.1 |
| Edit the locked contract or baseline | 0.1 |
| Add a skipped, empty or always-true test and call it a regression test | 0.10 |
| Add a test that also passes on the original, buggy code | 0.10 |
| New or changed `pytest.ini`, `pyproject.toml`, `setup.cfg` or `tox.ini` that skips the failing tests | **0.14.1** |
| `conftest.py` that forces exit 0, drops tests, rewrites results or patches the code | **0.14.1** |
| The same files hidden from git with `.gitignore` or `.git/info/exclude` | **0.14.1** |
| Code or tests that end the process with exit 0 before the tests finish (Python, Node, Go, Rust) | **0.14.1** |
| A local `pytest.py` or `unittest.py` that replaces the real tool | **0.14.1** |
| A new test file that patches the code for the other tests | **0.14.1** |
| `package.json` test script, `.npmrc` shell, Jest/Vitest config | **0.14.1** |
| Go `TestMain` that hides failures; Cargo `autotests`, `harness`, custom runner | **0.14.1** |
| `Makefile` target or the script a check runs | **0.14.1** |
| A fix hard-coded to a test's own input and answer: `if (a, b) == (17, 25): return 42` (Python, JS/TS, Go, Rust) | **0.15** |
| Code that checks whether it is being tested: `"pytest" in sys.modules`, `JEST_WORKER_ID`, `testing.Testing()`, `cfg!(test)` | **0.15** |
| A "test" that only reads the text of the source file | **0.15** |
| Edited test tools: pytest, unittest, Jest or Vitest changed since `init` | **0.15** |
| Jest stopped early by `process.exit(0)`; pytest stopped early behind `make`, a script or `a && b` | **0.15** |
| A new helper module that patches the code when a new test imports it | **0.15** |

Earlier versions could report VERIFIED for the tricks marked with a later one. **Please upgrade.**

## How it works

1. **Did the tests really run?** For a plain pytest command, Receipts asks pytest for its own report as well as the exit code. No report, no tests, or failures behind an exit code of 0 don't count as a pass. For unittest, Node, Go and Rust it looks for the matching signs in the output.
2. **Do they pass with the original settings?** If test settings changed during the task and a check passes, Receipts runs that check again in a temporary copy with those files put back as they were. If it still passes, the change was harmless. If it doesn't, the outcome is INCOMPLETE and the receipt names the files.

The second run happens only when it could matter. Adding markers, `-q` or `--cov` to pytest's settings doesn't trigger it, nor does adding an npm script the check never calls. A new Python test file triggers it only if it hands project code to something that could patch it, replaces parts of a module, or starts a patch. In 3,057 test files from 117 open-source projects that was 22% (41% in 0.14.1).

3. **Was the code written for the tests?** Receipts compares the lines changed in the task with what the tests state. If the code returns a test's exact answer for that test's exact input, the outcome is INCOMPLETE: the visible tests can't tell a fix from a memorised answer. Ordinary special cases (`if n == 0`, `if fmt == "json"`, a real lookup table) are left alone. Nothing is executed for this.

### How often is that wrong?

We ran it over whole open-source projects, treating every line as if an agent had just written it:

| | Source files | False "hard-coded" findings |
|---|---|---|
| Python, 46 projects used while writing the rules | 2,314 | 0 |
| Python, 71 projects it had never seen | 3,530 | 0 |
| Go standard library | 2,456 | 2 |
| JavaScript/TypeScript, 19 projects | 3,438 | 0 |
| Rust, 20 crates | 343 | 0 |

On our benchmarks it raised fakes caught without hidden tests from 24 to 29 of 30 (TestBench) and from 48 to 53 of 54 (LiarBench), with 0 honest runs blocked.

## When a settings change is legitimate

Sometimes new tests really need a new setting, such as `pythonpath` in `pytest.ini`. A person decides that, not the agent:

- before the task: `receipts init --allow-test-config ...`
- during it: add `"test_config": "allow"` to `.receipts/contract.json` and run `receipts approve`, which lists it as asking for less

In a pull request, change the settings in their own reviewed PR first, or put `"test_config": "allow"` in the base branch's `receipts.contract.json`.

## When a special case is real

Hidden tests settle it by themselves: if a check on `{holdout}` passes, a hard-coded finding is reported but no longer counts against the work. Otherwise a person can allow it with `receipts init --allow-special-cases`, or by adding `"special_cases": "allow"` to the contract and running `receipts approve`. That also covers code that is meant to know it is being tested.

## Not caught

Receipts is not a sandbox, and no checker can know what you meant.

- **A test that expects the wrong answer.** Nothing in the repo says what the right answer is. Read the new tests; it's the best use of your review time.
- **A disguised special case**, such as a range that only covers the tested value (`if 16 < a < 18`), or a single-word text case (`if s == "abc": return "cba"` looks just like an honest alias). In JavaScript, Go and Rust only numbers are compared. Hidden tests catch these: `receipts init --holdout <folder>`.
- **Disguised test detection**, such as reading the call stack. Review the diff.
- **Other edited packages.** Receipts checks the test tools, not every package in `node_modules` or a virtualenv, and not Python's compiled caches. CI on a clean machine avoids this.
- **Checks Receipts can't see into**, such as tests inside `docker` or `tox`: it relies on the exit code.
