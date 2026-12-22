# Verification integrity (v0.6)

Receipts' job is to say only what the evidence supports. v0.6 makes that explicit with six outcomes, closes several ways evidence could be wrong or missing, and records how much you can trust each receipt.

## Outcomes

| Outcome | Meaning | Exit | Legacy `verdict` (still written) |
|---|---|---|---|
| **VERIFIED** | Every check ran and passed, scope held, no false claims | 0 | `DONE`, or `DONE_WITH_UNPROVEN_CLAIMS` when some claims had no evidence (non-strict) |
| **FAILED** | A check failed, scope or protected files were violated, nothing changed when a change was required, or a claim is contradicted by the evidence | 1 | `NOT_DONE` |
| **UNVERIFIED** | Checks pass, but some claims have no evidence, in `--strict` mode | 1 | `UNPROVEN` |
| **INCOMPLETE** | Evidence is missing or untrustworthy: no checks, a check couldn't run (command not found, timeout, hidden tests missing), unreadable files, or checks changed the candidate while running | 1 | `NOT_DONE` |
| **TAMPERED** | The locked contract or baseline changed after a person locked it | 2 | `TAMPERED` |
| **BLOCKED** | Verification couldn't start: no contract, or another verification is running in the repo | 2 | `NO_CONTRACT` or `BLOCKED` |

Missing evidence never produces a success, in strict or normal mode. Exit codes are unchanged from v0.5 for existing outcomes, so scripts and hooks keep working. New receipts have `"receipts_version": 2` and an `outcome` field; read `outcome` going forward.

Priority when several apply: TAMPERED, then INCOMPLETE caused by checks changing the candidate (even failing results can't be trusted then), then FAILED, then other INCOMPLETE causes, then UNVERIFIED, then VERIFIED.

## What changed

- **Checks that change the candidate are caught.** Receipts snapshots every file before and after running the checks. If a check edits, adds or deletes candidate files (a formatter, a script that "fixes" output), the outcome is INCOMPLETE and the files are listed.
- **`receipts verify --isolated`** runs the checks in a temporary copy of the candidate files, so they can't change your working tree. Limitation: the copy has no `.git` folder, so checks that call `git` won't work there.
- **Stale receipts are detected.** Each receipt records `tree_sha256`, a hash of every candidate file. `receipts check .receipts/latest.json` exits 3 with `STALE` if files changed after the receipt was written.
- **One verification at a time.** A second `receipts verify` in the same repo returns BLOCKED instead of racing the first.
- **Crash-safe evidence.** Receipts are written to a temporary file, flushed to disk and renamed into place, so a crash leaves the old receipt or the new one, never half of one.
- **Secrets are redacted** from check output, problems, feedback and claims before signing: private keys, GitHub/OpenAI/Anthropic/AWS/Slack tokens, bearer tokens, `password=`/`api_key=` values, and the values of environment variables whose names contain TOKEN, SECRET, PASSWORD, API_KEY, PRIVATE_KEY or CREDENTIAL. The receipt says how many were removed. Redaction is pattern-based and can miss unusual secret formats; don't print secrets in checks.
- **Unreadable files** make the outcome INCOMPLETE instead of being silently left out of the snapshot.
- **Signer identity.** `receipts key` prints this machine's Ed25519 public key. Pin it with `receipts check RECEIPT.json --key KEY` or `RECEIPTS_TRUSTED_KEY=KEY`. HMAC receipts (no `[sign]` extra) can only be checked on the machine that made them.

## Assurance levels

Every receipt records `assurance`:

| Level | What it guarantees | What it doesn't |
|---|---|---|
| `local` | Checks were run by Receipts on this machine against a contract locked outside the repo | An agent with unrestricted shell access on the same machine could still interfere with files outside the repo or with the check processes |
| `local+isolated` | As above, and checks ran in a temporary copy, so they couldn't change the candidate | Same machine and user as the agent; not a sandbox |
| `ci-base` | Run in CI with the contract read from the base branch, so a pull request can't weaken it | Trusts the CI runner and the checks you wrote |

None of these levels is a security sandbox. For the strongest assurance, run `receipts verify --base` in CI on a runner the agent can't access.
