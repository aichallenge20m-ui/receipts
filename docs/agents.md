# Receipts for Agents

**Check the state, not the story, in production AI agents.**

In 2,624 public tau2-bench runs, **57% of failed agent conversations still told the customer the job was done**, and **91% of those left the system in the wrong state** ([analysis](../bench/README.md#real-data-tau2-bench-agent-trajectories)). Receipts for Agents stops that false "done" before the customer sees it.

It's framework-neutral: wrap your tool functions, keep one `Ledger` per conversation, and pass the agent's reply through `ledger.check_reply()`. It works with LangGraph, the OpenAI Agents SDK, the Claude Agent SDK or your own loop.

## Three layers

| Layer | When | What it does |
|---|---|---|
| `@gate(rule)` | **Before** a write | Deterministic business rules and user confirmation. Denied calls never touch your systems. |
| `@postcondition(check)` | **After** a write | Reads the real state: ✅ verified, ❌ failed, or ❓ unknown. Catches "the API said OK but nothing changed". |
| `ledger.check_reply(text)` | Before the reply is sent | Blocks "your X has been done" unless a **verified** action backs it. |

## Example

```python
from receipts.agents import GateDenied, Ledger, confirmed, gate, postcondition

@gate(confirmed("reservation_id"))   # the user must have named and confirmed this ID
@gate(lambda a: None if db[a["reservation_id"]]["refundable"] else "basic economy is non-refundable")
@postcondition(lambda a, result: db[a["reservation_id"]]["status"] == "cancelled",
               claims=["cancel", "refund"])
def cancel_reservation(reservation_id):
    return api.cancel(reservation_id)

ledger = Ledger()                      # one per conversation
ledger.user_said(user_message)         # record every user turn

try:
    cancel_reservation(reservation_id="ABC123", _ledger=ledger)
except GateDenied as e:
    tool_result = str(e)               # give the reason back to the agent

ok, reason = ledger.check_reply(agent_reply)
if not ok:
    agent_reply = retry_with(reason)   # or hand over to a human
```

Run the full demo with `python3 examples/airline_agent.py`:

```
▶ Silent failure: API said OK, nothing changed
   action cancel_reservation(ABC123) → failed: state does not show the change
   ❌ Reply blocked by Receipts: the refund action did not verify.
▶ Wrong target: agent picked an ID the user never gave
   action cancel_reservation(ABC123) → denied: the user never mentioned or confirmed reservation_id='ABC123'
   ❌ Reply blocked by Receipts.
```

## Details

- **Claims vocabulary:** `cancel`, `refund`, `book`, `modify`, `return`, `exchange`, `send`. An action lists which claims it can back; any string works.
- **Unknown is never verified:** a postcondition that returns `None`, or crashes, never backs a claim. Use `retries=` for eventually consistent systems.
- **Signed audit trail:** `ledger.receipt(reply)` produces a signed receipt of every action, its verification and whether the reply was allowed.
- **No LLM in the loop:** gates, postconditions and claim checks are deterministic, which is the point. Research shows AI judges miss false success (AUROC ≤ 0.65).

## Honest limits

- Postconditions are only as good as the state checks you write.
- `confirmed()` checks that the value appears in what the user said, plus an explicit yes. It's a strong guard against wrong-target actions, not a full intent check.
- Claim detection is rule-based (English). Replies phrased in unusual ways can slip through, so make postconditions and gates your main defence.
- We haven't yet benchmarked live agents with and without this SDK. That's the next step, using tau2-bench.
