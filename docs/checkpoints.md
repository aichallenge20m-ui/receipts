# Checkpoints and recovery (v0.9)

A checkpoint records exactly what a task's files looked like at one moment, and what was proven about that state. Use it to roll back when an agent makes things worse, or to hand a half-finished task to another agent or a person.

```bash
receipts checkpoint -m "parser done"   # save the current state
receipts checkpoints                   # list them
receipts resume                        # brief for the newest checkpoint
receipts resume verified               # brief for the newest verified one
receipts restore verified --dry-run    # what a rollback would change
receipts restore verified              # roll back (asks you to type "restore")
```

## What a checkpoint holds

- The SHA-256 of every candidate file (the same file set `receipts verify` looks at: tracked and untracked files, minus git-ignored and generated folders)
- A copy of every file added or modified since the task started, in a content-addressed store
- The contract's hash, and a summary of the receipt if one was written for exactly these files
- A note, with likely secrets redacted

Checkpoints are signed with the same key as receipts and stored outside the repo in `~/.receipts/checkpoints/`.

**Verified means proven.** A checkpoint is marked ✅ verified only when `.receipts/latest.json` has a valid signature, and its tree hash and contract hash equal the checkpoint's. A receipt for slightly different files doesn't count.

## When checkpoints are saved

- When you run `receipts checkpoint`
- Automatically, after every signed VERIFIED receipt
- Automatically, when the Claude Code Stop hook gives up after 3 failed attempts and hands over to a person (kind `handover`)
- Automatically, before every restore (kind `before-restore`)

## The resume brief

`receipts resume [ID]` prints Markdown that any agent or person can read:

- whether the files still match the checkpoint, and which changed since
- what was proven (receipt id and outcome), or a plain "not verified"
- the work so far: files added, modified or deleted since the task started
- the definition-of-done checklist (`- [x] REQ-2`, `- [ ] REQ-1 (unmet)`) and the checks
- what still needs fixing, from the receipt
- the rules: scope, protected tests, don't touch `.receipts/`, and run `receipts verify` when done

It warns at the top if the checkpoint's signature is invalid or the contract changed since. `--out brief.md` writes it to a file to paste into another agent.

## Restore

`receipts restore ID` makes the files match the checkpoint exactly. It rewrites changed files, recreates deleted ones, and removes files added since.

Before changing anything, it:

1. checks the checkpoint's signature
2. checks the contract is the same one the checkpoint was made under
3. checks every path is inside the repo (no `..`, `.git` or `.receipts`)
4. loads every byte it will write, either from the store or from git (index or HEAD), keeping it only if its SHA-256 matches the recorded hash

If any file can't be recovered exactly, it stops and changes nothing.

Then it saves the current state as a `before-restore` checkpoint, including every file it is about to overwrite or delete, and only then writes. `receipts restore <that id>` undoes the restore.

Git-ignored files (`.env`, local configs) are never touched. Without a terminal, `--yes` is required. `--dry-run` shows the plan and changes nothing.

## Limits

- Restore covers the files Receipts tracks for the task. It doesn't undo database changes, installed packages, or anything outside the repo.
- The content store keeps every version it saves. Clean it by deleting `~/.receipts/checkpoints/<repo id>/` when a task is finished.
- If the original content of a file was never stored and isn't in git, restoring it isn't possible, and restore says so instead of guessing.
- Like receipts, checkpoints signed with the HMAC fallback can only be checked on the machine that made them.
