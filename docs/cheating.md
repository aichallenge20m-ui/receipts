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

Versions before 0.14.1 could report VERIFIED for the tricks marked 0.14.1. **Please upgrade.**

## How it works

1. **Did the tests really run?** For a plain pytest command, Receipts asks pytest for its own report as well as the exit code. No report, no tests, or failures behind an exit code of 0 don't count as a pass. For unittest, Node, Go and Rust it looks for the matching signs in the output.
2. **Do they pass with the original settings?** If test settings changed during the task and a check passes, Receipts runs that check again in a temporary copy with those files put back as they were. If it still passes, the change was harmless. If it doesn't, the outcome is INCOMPLETE and the receipt names the files.

The second run happens only when test settings changed, or when a new Python test file runs unfamiliar code while it loads (for example `client = make_client()`) or replaces parts of a module. It makes that one verification slower; it doesn't change the result of honest work. A new `conftest.py` that just offers fixtures to new tests doesn't trigger it.

## When a settings change is legitimate

Sometimes new tests really need a new setting, such as `pythonpath` in `pytest.ini`. A person decides that, not the agent:

- before the task: `receipts init --allow-test-config ...`
- during it: add `"test_config": "allow"` to `.receipts/contract.json` and run `receipts approve`, which lists it as asking for less

In a pull request, change the settings in their own reviewed PR first, or put `"test_config": "allow"` in the base branch's `receipts.contract.json`.

## Not caught

Receipts is not a sandbox. The code under test runs in the same process as the tests.

- **A fix hard-coded to the visible test**, like `if (a, b) == (2, 3): return 5`. Use hidden tests: `receipts init --holdout <folder>`.
- **Code that detects it is being tested** and behaves differently. Hidden tests don't help much here; review the diff.
- **A test that checks the wrong thing**, such as the wrong expected value or the text of the source file. `receipts verify --mutate 10` helps; so does a requirement a person reviews.
- **A tampered environment:** edited packages in `node_modules` or a virtualenv, or a replaced `python` or `node`. CI on a clean machine avoids this.
- **Jest and Vitest early exits.** Config changes are covered, but Receipts doesn't check that every Jest or Vitest test finished, and these two are not run for real in Receipts' own CI.
- **Checks Receipts can't read**, such as `make test`: it notices a changed Makefile, but relies on the exit code for whether tests finished.
