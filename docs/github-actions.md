# Receipts in GitHub Actions (PR Receipts)

Every pull request gets one comment, updated on each push: each claim in the PR description marked ✅ proven / ❌ false / ⚠️ no evidence, the checks Receipts ran itself, what changed, and **👀 Look here first** flags for risky files (auth, payments, database, CI, dependencies, deleted files, edited tests, large changes).

## Setup

1. Lock the definition of done on your default branch:

   ```bash
   pip install "ryze-receipts[sign] @ git+https://github.com/aichallenge20m-ui/receipts"
   receipts init --task "Project contract" --allow "**"
   receipts export                 # writes receipts.contract.json
   git add receipts.contract.json && git commit -m "Add Receipts contract" && git push
   ```

2. Add `.github/workflows/receipts.yml`:

   ```yaml
   name: Receipts
   on:
     pull_request:
   permissions:
     contents: read
     pull-requests: write
   jobs:
     receipts:
       runs-on: ubuntu-latest
       steps:
         - uses: actions/checkout@v4
           with:
             fetch-depth: 0        # Receipts compares against the base branch
         # Install your project's dependencies so its tests can run, e.g.:
         # - run: pip install -r requirements.txt
         - uses: aichallenge20m-ui/receipts@v0
   ```

## Why it can't be gamed from the PR

The contract is read from the **base branch**, not from the pull request. A PR that edits `receipts.contract.json`, existing tests or CI files to make checks pass is flagged instead of trusted.

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `base` | `origin/<base branch>` | Ref the contract is read from and the diff is taken against |
| `claims` | PR body | Text to check as the agent's claims |
| `strict` | `false` | Fail when a claim has no evidence |
| `comment` | `true` | Post or update the PR comment |
| `python-version` | `3.12` | Python used to run Receipts |

Output: `verdict` (`DONE`, `DONE_WITH_UNPROVEN_CLAIMS`, `UNPROVEN`, `NOT_DONE` or `TAMPERED`).
