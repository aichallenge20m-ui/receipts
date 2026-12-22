# Launch kit

Repo: https://github.com/aichallenge20m-ui/receipts

## Show HN

Rules: you made it, people can try it now, no asking for votes.
- Title: `Show HN: Receipts – a Claude Code plugin that makes agents prove "done"`
- URL: https://github.com/aichallenge20m-ui/receipts
- Text:

> I analysed 2,624 public agent runs from tau2-bench. In 57% of the runs that failed, the agent still told the user the job was done. Checking its words against its own tool log caught under 1% of those: agents rarely invent actions, they take the wrong one and report it accurately. But 91% left the system in the wrong end state.
>
> So Receipts checks state, not the story. Before the agent starts you lock a definition of done (the lock is hashed and kept outside the repo). When the agent says done, Receipts runs your tests itself, diffs files against the baseline, refuses edits to existing tests, and can run hidden tests the agent never sees. Every claim gets a signed receipt: proven, false or no evidence.
>
> In Claude Code it's now a plugin: `/plugin marketplace add aichallenge20m-ui/receipts`, then `/plugin install receipts@ryze-receipts`. A PreToolUse hook blocks out-of-scope edits as they happen; a Stop hook won't let Claude finish while checks fail. There's also a CLI for Cursor/Codex (instruction-only there, documented) and a GitHub Action that reads the contract from the base branch.
>
> Zero required dependencies, MIT. Benchmarks and their caveats are in bench/. I'd love examples of false "done"s it misses.

## Reddit (r/ClaudeAI)

- Title: `I made Claude Code prove "done": a plugin that re-runs your tests before Claude can finish`
- Body:

> Data first: in 2,624 public tau2-bench agent runs, 57% of failures still told the user "done". Reading the summary (even against the tool log) caught under 1%; the end state showed 91%.
>
> Receipts is a free, open-source plugin:
> ```
> /plugin marketplace add aichallenge20m-ui/receipts
> /plugin install receipts@ryze-receipts
> ```
> Say "lock this task with Receipts". From then on, a PreToolUse hook blocks edits outside the task or to existing tests, and the Stop hook re-runs the checks when Claude says it's done. If they fail, Claude gets the exact failures and keeps going (max 3 times, then it hands over to you). It does nothing in repos you haven't locked.
>
> Repo, benchmarks and honest limits: https://github.com/aichallenge20m-ui/receipts
>
> What's the sneakiest fake "done" Claude has given you?

Post once in r/ClaudeAI with the flair the sub uses for projects; wait a week or more before a different sub, with copy rewritten for it.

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
