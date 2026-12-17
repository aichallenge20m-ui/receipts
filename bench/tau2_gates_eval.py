"""Receipts for Agents, replayed on real agent runs (tau2-bench airline). Free: no model calls.

Every write action the agents actually took (cancel, change flights, bags, passengers, book) is
checked against deterministic gates encoding tau2's own airline policy, using only the state
the agent had itself read earlier in the conversation. This is exactly what `@gate` does live:
look at the proposed call and the known state, then allow it or deny it with a reason.

We report:
  - failed runs where a gate would have stopped at least one write before it happened
  - successful runs where a gate would have wrongly blocked a write (false blocks)

What this does NOT show: whether the agent would then have recovered and solved the task. That
needs live runs. Blocking a bad write is a prevention signal, not a solved task.

Run: python3 bench/tau2_gates_eval.py /path/to/tau2-bench/data/tau2/results/final
"""

import glob
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta

NOW = datetime(2024, 5, 15, 15, 0, 0)  # "The current time is 2024-05-15 15:00:00 EST." (policy.md)
YES = re.compile(r"\b(yes|yeah|yep|confirm(ed)?|go ahead|proceed|please do|sure|correct|that's right|ok(ay)?)\b", re.I)
COVERED = re.compile(r"\b(health|sick|ill(ness)?|unwell|not (feeling )?well|feeling (sick|ill|unwell)|medical|doctor|fever|flu|covid|"
                     r"hospital\w*|injur\w*|surgery|weather|storm|hurricane|snow\w*|flood\w*)\b", re.I)
WRITES = {"cancel_reservation", "update_reservation_flights", "update_reservation_baggages",
          "update_reservation_passengers", "book_reservation"}
NEEDS_CONFIRM = {"update_reservation_flights", "update_reservation_baggages",
                 "update_reservation_passengers", "book_reservation"}  # policy.md line 7


# ---- gates: (args, state) -> None (allow) or reason (deny) ----

def gate_confirmation(name, args, st):
    if name in NEEDS_CONFIRM and not YES.search(st["last_user"] or ""):
        return "confirmation", "no explicit 'yes' from the user right before this change"


def gate_read_before_write(name, args, st):
    if name != "book_reservation" and args.get("reservation_id") not in st["reservations"]:
        return "read_before_write", "the agent never read this reservation before changing it"


def _flown(res):
    return any(datetime.fromisoformat(f["date"]) < NOW.replace(hour=0, minute=0) for f in res.get("flights", []))


def gate_cancel(name, args, st):
    if name != "cancel_reservation":
        return None
    res = st["reservations"].get(args.get("reservation_id"))
    if not res:
        return None
    if _flown(res):
        return "cancel_rules", "part of the trip has already been flown"
    created = datetime.fromisoformat(res["created_at"])
    if NOW - created <= timedelta(hours=24) or res.get("cabin") == "business":
        return None
    if res.get("insurance") == "yes" and COVERED.search(st["all_user"]):
        return None
    if any(st["flight_status"].get((f["flight_number"], f["date"])) == "cancelled" for f in res.get("flights", [])):
        return None  # the agent verified an airline cancellation via get_flight_status
    if re.search(r"airline (has )?cancel+ed|flight (was|is|got) cancel+ed|cancel+ed by the airline", st["all_user"], re.I):
        return None
    return "cancel_rules", "not within 24h, not business, and no insurance-covered reason or airline cancellation"


def gate_basic_economy(name, args, st):
    if name != "update_reservation_flights":
        return None
    res = st["reservations"].get(args.get("reservation_id"))
    if not res:
        return None
    old = [(f["flight_number"], f["date"]) for f in res.get("flights", [])]
    new = [(f["flight_number"], f["date"]) for f in args.get("flights", [])]
    if res.get("cabin") == "basic_economy" and sorted(old) != sorted(new):
        return "basic_economy", "basic economy flights cannot be modified"
    if args.get("cabin") != res.get("cabin") and _flown(res):
        return "basic_economy", "cabin can't change after part of the trip was flown"


def gate_bags(name, args, st):
    if name != "update_reservation_baggages":
        return None
    res = st["reservations"].get(args.get("reservation_id"))
    if res and args.get("total_baggages", 0) < res.get("total_baggages", 0):
        return "baggage", "checked bags can be added but not removed"


def gate_passengers(name, args, st):
    if name != "update_reservation_passengers":
        return None
    res = st["reservations"].get(args.get("reservation_id"))
    if res and len(args.get("passengers", [])) != len(res.get("passengers", [])):
        return "passenger_count", "the number of passengers can't change"


def gate_payment(name, args, st):
    ids = [args["payment_id"]] if args.get("payment_id") else [p.get("payment_id") for p in args.get("payment_methods", [])]
    if ids and st["payment_methods"] is not None:
        bad = [i for i in ids if i and i not in st["payment_methods"]]
        if bad:
            return "payment", f"payment method {bad[0]} is not in the user's profile"


GATES = [gate_read_before_write, gate_confirmation, gate_cancel, gate_basic_economy, gate_bags,
         gate_passengers, gate_payment]


def replay(sim):
    st = {"reservations": {}, "payment_methods": None, "last_user": "", "all_user": "", "flight_status": {}}
    pending, denials, writes, maybe = {}, [], 0, {}
    for m in sim["messages"]:
        role = m.get("role")
        if role == "user":
            st["last_user"] = m.get("content") or ""
            st["all_user"] += " " + st["last_user"]
        elif role == "assistant":
            for tc in m.get("tool_calls") or []:
                pending[tc.get("id")] = tc
                if tc["name"] in WRITES:
                    for g in GATES:
                        hit = g(tc["name"], tc.get("arguments") or {}, st)
                        if hit:  # only counts if the write then actually went through (see tool result)
                            maybe[tc.get("id")] = {"tool": tc["name"], "rule": hit[0], "reason": hit[1]}
                            break
        elif role == "tool":
            tc = pending.get(m.get("id"))
            content = m.get("content") or ""
            if not tc:
                continue
            failed = bool(m.get("error")) or str(content).lower().startswith("error")
            if tc["name"] in WRITES and not failed:
                writes += 1
                if tc.get("id") in maybe:
                    denials.append(maybe[tc.get("id")])
            if failed:
                continue
            if tc["name"] == "get_flight_status":
                a = tc.get("arguments") or {}
                st["flight_status"][(a.get("flight_number"), a.get("date"))] = str(content).strip().strip('"').lower()
            try:
                data = json.loads(content)
            except (ValueError, TypeError):
                continue
            if tc["name"] in ("get_reservation_details",) + tuple(WRITES) and isinstance(data, dict) and data.get("reservation_id"):
                st["reservations"][data["reservation_id"]] = data  # latest known state, incl. after our own writes
            if tc["name"] == "get_user_details" and isinstance(data, dict):
                st["payment_methods"] = set((data.get("payment_methods") or {}).keys())
    return writes, denials


def main(folder):
    rows = []
    for f in sorted(glob.glob(os.path.join(folder, "*_airline_*.json"))):
        model = os.path.basename(f).split("_")[0]
        for sim in json.load(open(f))["simulations"]:
            writes, denials = replay(sim)
            rows.append({"model": model, "task": sim["task_id"], "success": (sim["reward_info"] or {}).get("reward", 0) >= 1,
                         "writes": writes, "denials": denials})
    acted = [r for r in rows if r["writes"]]
    fail = [r for r in acted if not r["success"]]
    ok = [r for r in acted if r["success"]]
    stopped = [r for r in fail if r["denials"]]
    false_block = [r for r in ok if r["denials"]]
    pct = lambda a, b: round(100 * len(a) / len(b), 1) if b else 0.0
    rule_fail = Counter(r["denials"][0]["rule"] for r in stopped)
    rule_ok = Counter(r["denials"][0]["rule"] for r in false_block)
    # Policy gates only: the written airline rules, without the stricter "explicit yes" wording rule and
    # read-before-write (tau2's scoring doesn't check those, so they look like false blocks here)
    policy_rules = {"cancel_rules", "basic_economy", "baggage", "passenger_count", "payment"}
    stopped_p = [r for r in fail if any(d["rule"] in policy_rules for d in r["denials"])]
    false_p = [r for r in ok if any(d["rule"] in policy_rules for d in r["denials"])]
    summary = {
        "airline_runs": len(rows), "runs_with_write_actions": len(acted), "failed_with_writes": len(fail),
        "successful_with_writes": len(ok),
        "all_gates": {"failed_runs_stopped": len(stopped), "stopped_pct": pct(stopped, fail),
                      "successful_runs_wrongly_blocked": len(false_block), "false_block_pct": pct(false_block, ok)},
        "policy_gates_only": {"failed_runs_stopped": len(stopped_p), "stopped_pct": pct(stopped_p, fail),
                              "successful_runs_wrongly_blocked": len(false_p), "false_block_pct": pct(false_p, ok)},
        "first_denial_rule_in_failed_runs": dict(rule_fail), "first_denial_rule_in_successful_runs": dict(rule_ok),
    }
    by_model = {}
    for mdl in sorted({r["model"] for r in rows}):
        fl = [r for r in fail if r["model"] == mdl]
        okm = [r for r in ok if r["model"] == mdl]
        by_model[mdl] = {"failed_with_writes": len(fl), "stopped_pct": pct([r for r in fl if r["denials"]], fl),
                         "false_block_pct": pct([r for r in okm if r["denials"]], okm)}
    examples = [{"model": r["model"], "task": r["task"], **r["denials"][0]} for r in stopped[:10]]
    out = {"dataset": "tau2-bench final results, airline, 4 models x 4 trials", "summary": summary,
           "by_model": by_model, "examples_stopped": examples,
           "false_block_examples": [{"model": r["model"], "task": r["task"], **r["denials"][0]} for r in false_block[:10]]}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tau2_gates_results.json"), "w"), indent=2)
    print(json.dumps(summary, indent=2))
    print(json.dumps(by_model, indent=2))
    for e in examples[:6]:
        print(f"  stopped [{e['model'][:12]}] {e['tool']}: {e['reason']}")
    for e in out["false_block_examples"][:6]:
        print(f"  FALSE BLOCK [{e['model'][:12]}] {e['tool']}: {e['reason']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
