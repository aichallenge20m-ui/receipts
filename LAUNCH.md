# Launch kit

Repo: https://github.com/aichallenge20m-ui/receipts

## Show HN

**Title:** Show HN: Receipts – 57% of failed AI agent runs claim success; check the state, not the story

**Body:**
I looked at 2,624 public agent runs from tau2-bench (Claude 3.7, GPT-4.1, GPT-4.1-mini, o4-mini on airline and retail tasks). In 57% of the runs that failed, the agent still told the user the job was done.

The surprising part: checking the agent's words against its own tool log catches under 1% of those. Agents rarely claim actions they never took. They take the wrong action and then report it accurately. But 91% of the false successes left the system in the wrong end state.

So I built Receipts, a small local CLI for coding agents (zero required dependencies) that checks state instead of reading the story:
- locks a definition of done before the agent starts (hashed; the lock lives outside the repo)
- runs your tests and build itself and diffs the files against the baseline
- protects existing tests, so "fixing" a test to match the bug fails
- hidden tests stored outside the repo catch hardcoded answers
- signs every receipt: ✅ proven / ❌ false / ⚠️ no evidence
- after deploy, a canary receipt confirms the new version is actually serving traffic within error limits (or says "deployed, not yet verified")

There's a Claude Code Stop hook that blocks the agent from finishing until the receipt passes, an AGENTS.md snippet for Cursor and Codex, and a GitHub Action that reads the contract from the base branch so a PR can't weaken it.

The analysis script and the caveats are in bench/. I'd love real examples of fake "done"s for the next benchmark.

https://github.com/aichallenge20m-ui/receipts

## Reddit (r/ClaudeAI, r/cursor, r/ChatGPTCoding)

**Title:** I checked 2,624 public AI agent runs: in 57% of failures the agent still said "done". So I built a hook that makes it prove it.

Data: tau2-bench's public trajectories. The agent usually did *something*, just the wrong thing, so reading its summary, or even its tool log, doesn't catch it. Checking the end state does (91%).

So I built Receipts: `receipts install claude` adds a Stop hook. When Claude tries to finish, Receipts runs your tests itself, checks that no existing tests were edited or skipped and that nothing outside the task changed, and can run hidden tests the agent never sees. If the work doesn't hold up, Claude is blocked with the exact failures and keeps going (at most 3 retries, then it hands over to you).

It also works with Cursor and Codex through AGENTS.md, and as a GitHub Action. Free, open source, runs locally: https://github.com/aichallenge20m-ui/receipts

What's the sneakiest fake "done" your agent has pulled?

## X / LinkedIn

1. I analysed 2,624 public AI agent runs (tau2-bench). In 57% of failed runs, the agent still told the user the job was done. 🧵
2. Claude 3.7: 80%. GPT-4.1: 56%. GPT-4.1-mini: 52%. o4-mini: 45%.
3. Checking the agent's words against its tool log caught under 1%. It wasn't inventing actions; it was doing the wrong one and reporting it accurately.
4. 91% showed up in the end state. Lesson: check the state, not the story.
5. So we built Receipts: lock the definition of done, run the checks yourself, protect the tests, use hidden tests, sign a receipt. Free and open source, with a Claude Code hook and a GitHub Action. https://github.com/aichallenge20m-ui/receipts

## Product Hunt

- **Tagline:** Make AI agents prove their work is done
- **Description:** In public agent benchmarks, 57% of failed runs still claim success. Receipts checks AI coding agents' "done" against reality: it runs the tests itself, protects them from tampering, keeps changes in scope, runs hidden tests and signs a receipt. Works with Claude Code, Cursor, Codex and GitHub PRs.

## Checklist

- [x] GitHub repo, release v0.2.0, `v0` tag for the Action
- [x] Demo GIF in the README
- [x] Real-data analysis (tau2-bench)
- [ ] Post: HN (weekday 8–10am US Eastern = 6:30–8:30pm IST), Reddit, X/LinkedIn
- [ ] Product Hunt (needs a scheduled launch day and gallery images)
