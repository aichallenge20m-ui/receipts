# FAQ and troubleshooting

**Is this an AI judge?** No. Receipts never asks a model whether the work is good. It runs your checks, diffs files against a locked baseline and applies fixed rules. Same input, same verdict.

**Does anything leave my machine?** Receipts itself makes no network calls; it runs locally. The only commands it runs are the checks in your contract (tests, builds, a canary health query), which do whatever you wrote them to do. Receipts are stored in `.receipts/` in your repo and the contract lock in `~/.receipts` (override with `RECEIPTS_HOME`).

**`receipts verify` says "no contract".** Run `receipts init --task "..."` first, in the same repo.

**It says TAMPERED.** The contract, baseline or lock changed after it was locked. If you changed it on purpose, run `receipts approve` yourself (it needs an interactive terminal, so an agent can't run it).

**My agent legitimately needs to edit an existing test.** Existing tests are protected by default. Edit `.receipts/contract.json` (`scope.protected`) and run `receipts approve`.

**The Stop hook keeps blocking Claude.** It shows the exact failing checks. After 3 blocked attempts Receipts hands over to you. To stop it for this repo, delete `.receipts/contract.json`.

**Tests take long.** Each check has a 600-second default timeout (`receipts verify --timeout N`). The Claude Code Stop hook allows up to 15 minutes.

**Windows?** Untested so far. Reports and fixes are welcome.

**Claims in another language?** Claim matching uses English keyword rules. The verdict itself depends on the checks, not the wording, so it still works; only the per-claim breakdown is less detailed.

**How do I report a false "done" Receipts missed, or a false alarm?** Open an issue with the "Missed or wrong verdict" template. These reports directly shape the next benchmark.

**How do I uninstall cleanly?** `pip uninstall ryze-receipts` (or `/plugin uninstall receipts` in Claude Code). Your signing key and contract locks stay in `~/.receipts` on purpose, so upgrading never loses your signer identity. Delete that folder yourself if you want them gone; receipts already in your repos (`.receipts/`) stay until you delete them.

**What does INCOMPLETE mean?** Some evidence was missing or can't be trusted, for example a check couldn't run, a file couldn't be read, or a check changed your files while running. It's never treated as success. See [verification-integrity.md](verification-integrity.md).
