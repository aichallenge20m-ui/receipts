# Definition of done (v0.7)

Receipts can turn a task into numbered requirements and check each one on its own evidence. Nothing here uses a model or the network: templates, keyword rules and file checks only, so the same task in the same repo always gives the same definition of done.

## Use it

```bash
receipts dod --task "Fix crash on empty email"        # preview, locks nothing
receipts init --task "Fix crash on empty email" --dod auto
receipts init --task "..." --dod refactor -r "Reviewed by Priya"
```

Without `--dod`, nothing changes from 0.6: the contract has no requirements and outcomes are judged exactly as before.

## How the template is chosen

`--dod auto` checks the task text against these rules in order and uses the first that matches:

| Order | Template | Matches words like |
|---|---|---|
| 1 | security | security, vulnerability, CVE-…, XSS, CSRF, injection, sanitize |
| 2 | auth | login, sign in, sign up, auth, password, session, OAuth, SSO, 2FA |
| 3 | dependency | bump, upgrade X to 1.2, update dependencies/packages |
| 4 | refactor | refactor, clean up, restructure, rename, extract, simplify |
| 5 | docs | docs, documentation, README, docstring, typo, changelog, comment |
| 6 | bugfix | fix, bug, crash, broken, regression, error, wrong, fails |
| 7 | feature | add, implement, support, introduce, create, new, enable |

If nothing matches, you get one generic requirement (the checks pass). If the guess is wrong, name the template: `--dod bugfix`. Always preview with `receipts dod` if you're unsure.

## The templates

Test and dependency-file patterns come from the languages detected in the repo (Python, JavaScript/TypeScript, Go, Rust, Java, Ruby).

| Template | Requirements |
|---|---|
| bugfix | a new, sound regression test · it fails on the original code (Python + pytest, v0.10) · checks pass · existing tests not edited or deleted |
| feature | new tests · checks pass · existing tests untouched · docs or changelog updated (advisory) |
| refactor | tests not added, edited or deleted · checks pass · dependencies unchanged |
| docs | only documentation files change · checks pass |
| dependency | a manifest or lock file changes · checks pass · existing tests untouched |
| security | a test showing the fix · checks pass · existing tests untouched · no secrets added · 👤 root cause fixed |
| auth | tests for the sign-in behaviour · checks pass · existing tests untouched · no secrets added · 👤 passwords hashed, never logged |

## Evidence types

Each requirement lists its evidence in `.receipts/contract.json`. Edit it, then run `receipts approve` yourself to re-lock.

| Type | Passes when |
|---|---|
| `check` | the named contract check ran and passed |
| `added` | a new file matches one of `paths` |
| `changed` | an added, modified or deleted file matches one of `paths` |
| `unchanged` | no changed file matches any of `paths` |
| `only_changed` | every changed file matches `paths` (and something changed) |
| `absent` | `pattern` (a regex, or `"secrets"`) is not in any added or modified file |
| `present` | `pattern` is found in a candidate file matching `paths` |
| `protected` | no existing protected file (tests, CI) was edited or deleted |
| `tests_sound` | added/modified test files have no skips, `.only`, vacuous, empty or weakened tests (v0.10) |
| `fails_on_baseline` | the new test files fail on the original code (Python + pytest, v0.10) |
| `mutation_score` | at least `min` of the sampled mutants were caught (needs `--mutate N`, v0.10) |
| `manual` | never: a person has to judge it |

Example:

```json
{"id": "REQ-4", "text": "No debug prints", "required": true,
 "evidence": [{"type": "absent", "pattern": "print\\("}]}
```

## How requirements affect the outcome

| Requirement status | Required | Advisory (`"required": false`) |
|---|---|---|
| met ✅ | counts toward VERIFIED | shown |
| unmet ❌ | FAILED, with a fix sent to the agent | shown only |
| incomplete ⚠️ (evidence couldn't be produced, e.g. the check doesn't exist) | INCOMPLETE | shown only |
| manual 👤 | normal mode: VERIFIED with legacy verdict DONE_WITH_UNPROVEN_CLAIMS · `--strict`: UNVERIFIED | shown only |

A 👤 requirement is never reported as proven.

## Anti-weakening

The requirements are part of the locked contract, so changing them without a person re-approving gives TAMPERED, as in 0.6.

When a person does re-approve, Receipts compares the new contract with the one approved before (kept with the lock, outside the repo) and lists everything that asks for less: a requirement removed, made optional or reworded, evidence dropped, a check removed or its command changed, scope widened, a protection removed, or "done" no longer requiring a change. You have to type `WEAKEN` to accept. Adding requirements or checks is never flagged.

In CI (`--base`), the contract always comes from the base branch. If the branch also edits `receipts.contract.json` to ask for less, the receipt lists what was weakened.

Contracts approved before 0.7 have no stored copy, so the first re-approval says weakening can't be compared.

## Limits

- Keyword rules can pick the wrong template. Preview with `receipts dod` and name the template if needed.
- Since v0.10, Python bug fixes also prove the new test fails on the original code. Other languages still only check that a new, sound test file exists. A hardcoded answer can pass a reproducing test; hidden tests (`--holdout`) catch that.
- `absent: secrets` uses the same patterns as receipt redaction: common token formats and `password=...`-style assignments. It is a safety net, not a secret scanner.
- Requirements that need judgement stay 👤. Receipts won't guess.
