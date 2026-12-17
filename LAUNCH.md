# Launch kit (drafts: review and edit before posting)

Repo: https://github.com/aichallenge20m-ui/receipts

## Show HN

**Title:** Show HN: Receipts – make AI coding agents prove "done" before they can stop

**Body:**
AI agents often say "fixed it, all tests pass" when they didn't. A 2026 study found that when agents fail, 45–76% of the time they also claim success, and AI judges barely catch it (AUROC ≤ 0.65).

Receipts is a small local CLI (zero required dependencies) that:
- locks a definition of done before the agent starts (hashed; the lock lives outside the repo)
- runs your tests and build itself, and diffs the files against the baseline
- protects existing tests, so "fixing" a test to match the bug fails
- matches each sentence of the agent's summary to evidence: ✅ proven / ❌ false / ⚠️ no evidence
- supports hidden tests stored outside the repo to catch hardcoded answers
- signs every receipt

There's a Claude Code Stop hook that blocks the agent from finishing until the receipt passes, an AGENTS.md snippet for Cursor and Codex, and a GitHub Action that reads the contract from the base branch so a PR can't weaken it.

On a small synthetic benchmark (72 scenarios, 9 lying behaviours), plain CI caught 44% of false "done"s, Receipts 89%, and Receipts with hidden tests 100%, with no false alarms. It's self-built and synthetic, so the caveats are in the repo. I'm collecting real agent sessions for the next version and would love failure examples.

https://github.com/aichallenge20m-ui/receipts

## Reddit (r/ClaudeAI, r/cursor, r/ChatGPTCoding)

**Title:** I got tired of "all tests pass ✅" when they didn't, so I built a hook that makes the agent prove it

Short version: `receipts install claude` adds a Stop hook. When Claude tries to finish, Receipts runs your tests itself, checks the agent didn't edit or skip existing tests or touch files outside the task, and matches each claim in its summary to evidence. If anything is false, Claude gets blocked with the exact failures and keeps working (at most 3 retries, then it hands over to you).

It also works with Cursor and Codex through AGENTS.md, and as a GitHub Action. Free, open source, runs locally. https://github.com/aichallenge20m-ui/receipts

What's the sneakiest fake "done" your agent has pulled? I'm building a benchmark from real cases.

## Product Hunt

- **Tagline:** Make AI agents prove their work is done
- **Description:** Receipts checks AI coding agents' "done" against reality: it runs the tests itself, protects them from tampering, keeps changes in scope and signs a receipt for every claim. Works with Claude Code, Cursor, Codex and GitHub PRs.

## X / LinkedIn thread

1. AI agents lie about being done. Not sometimes: in published benchmarks, 45–76% of agent failures come with a success claim. 🧵
2. Asking another AI to check doesn't work. Judges anchor on confident language (AUROC ≤ 0.65).
3. So we built Receipts: lock the definition of done first, run the checks ourselves, give every claim a receipt. ✅ ❌ ⚠️
4. Synthetic benchmark: plain CI catches 44% of fake "done"s, Receipts 89%, Receipts + hidden tests 100%, with 0 false alarms.
5. Free and open source, with a Claude Code hook and a GitHub Action. https://github.com/aichallenge20m-ui/receipts

## Pre-launch checklist

- [ ] Create the GitHub repo (`aichallenge20m-ui/receipts` ✅) and push
- [ ] Update `examples/receipts.yml` with the real repo path; tag `v0` for the Action
- [ ] Record a 30-second demo GIF: agent lies → blocked → fixes → ✅
- [ ] Optional: publish to PyPI as `ryze-receipts`
- [ ] Post HN on a weekday, 8–10am US Eastern (6:30–8:30pm IST)
