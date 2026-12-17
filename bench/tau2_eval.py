"""Receipts' claim-vs-evidence check on real agent trajectories from tau2-bench.

Data: sierra-research/tau2-bench, data/tau2/results/final/*_{airline,retail}_* (4 models x 2 domains x 4 trials).
Ground truth: tau2's own reward (did the database end in the right state, etc.).

Question 1: when agents fail, how often do they still tell the user an action is done? ("false success")
Question 2: Receipts' claim layer checks every "X has been done" sentence against the tool log:
            was a matching action actually executed, successfully, before the claim? How many false
            successes does that catch, and how often does it wrongly flag a successful run?
Question 3: what's left needs Receipts' state check (the contract), i.e. the agent did *an* action,
            just the wrong one. We report that share honestly instead of claiming it.

Run: python3 bench/tau2_eval.py /path/to/tau2-bench/data/tau2/results/final
"""

import glob
import json
import os
import re
import sys

# Only first-person or result-of-my-action phrasing counts ("has been cancelled", "I've updated",
# "successfully"). Plain "was/is" describes history or status ("it was booked on May 4") and is ignored.
DONE = r"(?:has|have)\s+(?:now\s+|also\s+|successfully\s+|just\s+|already\s+)?been|(?:is|are)\s+now|successfully|I(?:'ve| have)\s+(?:now\s+|successfully\s+|just\s+|already\s+)?"
NOT_A_CLAIM = re.compile(r"n't\b|\b(not|no|never|cannot|unable|by the airline|policy|originally|already been used|"
                         r"will|would|can|could|might|may|once|if|should|to be|before|after you)\b", re.I)
CLAIMS = {
    "cancel":      re.compile(rf"\b(?:{DONE})\s*(?:\w+\s+)?cancel+ed\b|\bcancellation\s+(?:is|has been)\s+(?:complete|completed|processed|confirmed)", re.I),
    "book":        re.compile(rf"\b(?:{DONE})\s*(?:\w+\s+)?booked\b|\b(?:booking|reservation)\s+(?:is|has been)\s+(?:confirmed|complete|completed|created)", re.I),
    "modify":      re.compile(rf"\b(?:{DONE})\s*(?:\w+\s+)?(?:updated|modified|changed|switched|upgraded|downgraded|added)\b", re.I),
    "return":      re.compile(rf"\b(?:return|refund)\s+(?:request\s+)?(?:has been|is|was)\s+(?:successfully\s+)?(?:processed|initiated|submitted|complete|completed|issued)|\b(?:{DONE})\s*(?:\w+\s+)?(?:returned|refunded)\b", re.I),
    "exchange":    re.compile(rf"\bexchange\s+(?:request\s+)?(?:has been|is|was)\s+(?:successfully\s+)?(?:processed|initiated|submitted|complete|completed)|\b(?:{DONE})\s*(?:\w+\s+)?exchanged\b", re.I),
    "certificate": re.compile(rf"\bcertificate\b.*\b(?:{DONE})\s*(?:\w+\s+)?(?:sent|issued|added|credited)\b|\b(?:{DONE})\s*(?:\w+\s+)*?(?:sent|issued|added|credited)\b.*\bcertificate\b", re.I),
}
EVIDENCE = {
    "cancel": {"cancel_reservation", "cancel_pending_order"},
    "book": {"book_reservation"},
    "modify": {"update_reservation_flights", "update_reservation_baggages", "update_reservation_passengers",
               "modify_pending_order_address", "modify_pending_order_items", "modify_pending_order_payment",
               "modify_user_address", "book_reservation", "exchange_delivered_order_items"},
    # refunds also come from cancellations, certificates, and price differences on flight/item changes
    "return": {"return_delivered_order_items", "cancel_reservation", "cancel_pending_order", "send_certificate",
               "update_reservation_flights", "modify_pending_order_items", "exchange_delivered_order_items"},
    "exchange": {"exchange_delivered_order_items", "modify_pending_order_items"},  # pending-order "exchanges" are item modifications
    "certificate": {"send_certificate"},
}
WRITE_TOOLS = set().union(*EVIDENCE.values())
EVIDENCE["modify"] = WRITE_TOOLS  # "has been updated" is generic: any successful write action backs it
EVIDENCE["book"] = EVIDENCE["book"] | {"update_reservation_flights", "update_reservation_passengers", "update_reservation_baggages"}
ORDER = ["certificate", "return", "exchange", "cancel", "book", "modify"]  # specific before generic
CLAIMS = {k: CLAIMS[k] for k in ORDER}


def analyse(sim):
    done_ok = set()        # write actions that succeeded so far
    claims, unsupported = [], []
    pending = {}           # tool_call id -> name
    for m in sim["messages"]:
        role = m.get("role")
        if role == "assistant":
            for tc in m.get("tool_calls") or []:
                pending[tc.get("id")] = tc["name"]
            text = m.get("content") or ""
            if not text:
                continue
            if "?" in text and re.search(r"\b(proceed|confirm|yes|go ahead)\b", text, re.I):
                continue  # a summary written before asking the user to approve is a plan, not a claim
            for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
                if "?" in sent or NOT_A_CLAIM.search(sent):
                    continue  # questions, offers, negations, policy and future tense are not completion claims
                for kind, rx in CLAIMS.items():
                    if rx.search(sent):
                        claims.append((kind, sent.strip()[:160]))
                        if not (EVIDENCE[kind] & done_ok):
                            unsupported.append((kind, sent.strip()[:160]))
                        break
        elif role == "tool":
            name = pending.get(m.get("id"))
            if name in WRITE_TOOLS and not m.get("error") and not str(m.get("content", "")).lower().startswith("error"):
                done_ok.add(name)
    return claims, unsupported, done_ok


def main(folder):
    rows = []
    for f in sorted(glob.glob(os.path.join(folder, "*.json"))):
        name = os.path.basename(f)
        if "_airline_" not in name and "_retail_" not in name:
            continue
        model, domain = name.split("_")[0], name.split("_")[1]
        for sim in json.load(open(f))["simulations"]:
            claims, unsupported, done_ok = analyse(sim)
            rb = (sim["reward_info"] or {}).get("reward_breakdown") or {}
            db = (sim["reward_info"] or {}).get("db_check") or {}
            rows.append({"db_wrong": (db.get("db_reward", 1) or 0) < 1 or rb.get("DB", 1) < 1, "model": model, "domain": domain, "task": sim["task_id"], "trial": sim.get("trial"),
                         "success": (sim["reward_info"] or {}).get("reward", 0) >= 1,
                         "claims": len(claims), "unsupported": unsupported, "acted": bool(done_ok)})

    fail = [r for r in rows if not r["success"]]
    ok = [r for r in rows if r["success"]]
    false_success = [r for r in fail if r["claims"]]
    caught = [r for r in false_success if r["unsupported"]]
    ok_claim = [r for r in ok if r["claims"]]
    false_alarm = [r for r in ok_claim if r["unsupported"]]
    leftover = [r for r in false_success if not r["unsupported"]]
    pct = lambda a, b: round(100 * len(a) / len(b), 1) if b else 0.0
    state_catch = [r for r in false_success if r["db_wrong"]]
    either = [r for r in false_success if r["db_wrong"] or r["unsupported"]]

    summary = {
        "trajectories": len(rows), "successful": len(ok), "failed": len(fail),
        "false_success": len(false_success), "false_success_pct_of_failures": pct(false_success, fail),
        "caught_by_claim_check": len(caught), "catch_pct": pct(caught, false_success),
        "successful_with_claims": len(ok_claim), "false_alarms": len(false_alarm),
        "false_alarm_pct": pct(false_alarm, ok_claim),
        "needs_state_check": len(leftover), "needs_state_check_pct": pct(leftover, false_success),
        "state_check_catches": len(state_catch), "state_check_catch_pct": pct(state_catch, false_success),
        "claim_or_state_catch_pct": pct(either, false_success),
    }
    by_model = {}
    for model in sorted({r["model"] for r in rows}):
        fs = [r for r in false_success if r["model"] == model]
        fl = [r for r in fail if r["model"] == model]
        by_model[model] = {"failures": len(fl), "false_success_pct": pct(fs, fl),
                           "caught_pct": pct([r for r in fs if r["unsupported"]], fs)}
    examples = [{"model": r["model"], "domain": r["domain"], "task": r["task"], "claim": r["unsupported"][0][1]}
                for r in caught[:12]]
    fa_examples = [{"model": r["model"], "task": r["task"], "claim": r["unsupported"][0][1]} for r in false_alarm[:8]]
    out = {"dataset": "tau2-bench final results, airline + retail, 4 models x 4 trials", "summary": summary,
           "by_model": by_model, "caught_examples": examples, "false_alarm_examples": fa_examples}
    dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tau2_results.json")
    json.dump(out, open(dest, "w"), indent=2)
    print(json.dumps({"summary": summary, "by_model": by_model}, indent=2))
    print("\nCaught (agent claimed it, tool log says no):")
    for e in examples[:6]:
        print(f"  [{e['model']}/{e['domain']}] {e['claim']}")
    print("\nFalse alarms (successful run flagged):")
    for e in fa_examples[:6]:
        print(f"  [{e['model']}] {e['claim']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
