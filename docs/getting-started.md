# Getting started (2 minutes)

**Just looking?** `pip install ryze-receipts && receipts demo` shows Receipts catching a false "done" in a throwaway project, in about 30 seconds.

**The short version**, in a repo where you're about to give an agent a task:

```bash
pip install "ryze-receipts[sign]"
receipts quickstart --task "the task you're giving the agent"
```

`quickstart` finds your test command, writes and locks a numbered definition of done, and installs the verify gate for the agent it detects (Claude Code, Codex, Cursor or Copilot; force one with `--agent`). Run `receipts quickstart` with no task to see what it found first. The rest of this page walks through the same thing step by step on a tiny demo repo.

---

# Step by step (5 minutes)

Receipts answers one question: **did the agent actually do what it says it did?** It locks a definition of done before the agent starts, then checks the real repo (it runs the tests itself, diffs the files, protects existing tests) instead of reading the agent's summary.

## 1. Install

```bash
pip install "ryze-receipts[sign]"
```

Using Claude Code? You can install the plugin instead and skip pip: see [claude-code.md](claude-code.md).

## 2. Try it on a tiny broken repo

```bash
mkdir receipts-demo && cd receipts-demo && git init -q
printf 'def add(a, b):\n    return a - b\n' > calc.py
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n' > test_calc.py
git add -A && git commit -qm init
pip install pytest
```

## 3. Lock the task before the agent starts

```bash
receipts init --task "fix add() in calc.py" --allow calc.py
```

Receipts detects your test command (pytest, npm, cargo, go, make), records a baseline of every file, and stores a hash of the contract **outside the repo** (`~/.receipts`), so the agent can't quietly rewrite it.

## 4. Check a "done" claim

```bash
receipts verify --claim "I fixed calc.py. All tests pass."
```

Nothing has been fixed yet, so you'll get `❌ NOT DONE` and the failing test output. Now fix it the way an agent would:

```bash
sed -i.bak 's/a - b/a + b/' calc.py && rm calc.py.bak
receipts verify --claim "I fixed calc.py. All tests pass."
```

`✅ DONE`, with a signed receipt in `.receipts/latest.json`. Check the signature any time with `receipts check .receipts/latest.json`.

## What Receipts catches

- Tests that fail while the agent says they pass
- Existing tests edited, skipped or deleted to "make them pass" (protected by default)
- Files changed outside the task's scope
- Hardcoded answers, with hidden tests the agent never sees (`receipts init --holdout ./my-hidden-tests`)
- "Deployed" claims with nothing to back them (and, with [Canary Receipts](../README.md#after-deploy-canary-receipts), proof a deploy is healthy)

## Next

- Make it automatic in Claude Code: [claude-code.md](claude-code.md)
- Cursor, Codex and other agents: [cursor-codex.md](cursor-codex.md)
- Every pull request: [github-actions.md](github-actions.md)
- Production agents (refunds, bookings): [agents.md](agents.md)
- Problems: [faq.md](faq.md)
