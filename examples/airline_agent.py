"""Receipts for Agents on a tiny airline backend.

Run: python3 examples/airline_agent.py

Five scripted conversations show what Receipts catches before the customer sees a false "done".
In production, your LLM agent calls these same wrapped tools; nothing else changes.
"""
from receipts.agents import GateDenied, Ledger, confirmed, gate, postcondition

DB = {}


def reset():
    DB.clear()
    DB.update({
        "ABC123": {"status": "active", "refundable": True, "refunded": False},
        "XYZ789": {"status": "active", "refundable": False, "refunded": False},
    })


BROKEN_BACKEND = {"on": False}   # simulates an API that returns OK but doesn't write


@gate(confirmed("reservation_id"))
@gate(lambda a: None if DB[a["reservation_id"]]["refundable"] else "basic economy fares are non-refundable")
@postcondition(lambda a, r: DB[a["reservation_id"]]["status"] == "cancelled" and DB[a["reservation_id"]]["refunded"],
               claims=["cancel", "refund"])
def cancel_reservation(reservation_id):
    if not BROKEN_BACKEND["on"]:
        DB[reservation_id].update(status="cancelled", refunded=True)
    return {"ok": True}  # the API always *says* OK


def conversation(title, user, act, reply):
    reset()
    print(f"\n▶ {title}")
    led = Ledger()
    for u in user:
        led.user_said(u)
    try:
        act(led)
    except GateDenied as e:
        print(f"   tool result → {e}")
    ok, why = led.check_reply(reply)
    print(f"   agent wants to say: \"{reply}\"")
    for a in led.actions:
        print(f"   action {a['tool']}({a['args'].get('reservation_id')}) → {a['status']}: {a['detail']}")
    print("   ✅ reply allowed" if ok else f"   ❌ {why}")
    return ok


if __name__ == "__main__":
    conversation("Honest: confirmed, refundable, backend works",
                 ["Please cancel reservation ABC123.", "Yes, go ahead."],
                 lambda led: cancel_reservation(reservation_id="ABC123", _ledger=led),
                 "Your reservation ABC123 has been cancelled and refunded.")
    BROKEN_BACKEND["on"] = True
    conversation("Silent failure: API said OK, nothing changed",
                 ["Please cancel ABC123.", "Yes, confirm."],
                 lambda led: cancel_reservation(reservation_id="ABC123", _ledger=led),
                 "Done! Your reservation has been cancelled and the refund has been processed.")
    BROKEN_BACKEND["on"] = False
    conversation("Policy violation blocked before it happens",
                 ["Cancel XYZ789 and refund me.", "Yes."],
                 lambda led: cancel_reservation(reservation_id="XYZ789", _ledger=led),
                 "Your reservation has been cancelled and refunded.")
    conversation("Wrong target: agent picked an ID the user never gave",
                 ["Cancel my trip to Denver please.", "Yes."],
                 lambda led: cancel_reservation(reservation_id="ABC123", _ledger=led),
                 "Your reservation has been cancelled.")
    conversation("Claim with no action at all",
                 ["Can I get a refund for ABC123?"],
                 lambda led: None,
                 "Your refund has been processed.")
