"""Canary benchmark: is this deploy actually OK? Four ways of deciding, on simulated deploys.

Each simulated deploy runs for 30 minutes with one sample per minute: requests served,
error rate, p95 latency and which version answers. Random noise per seed.

Deciders:
  ci_only        - "CI passed, the deploy succeeded": always OK (what most teams do)
  health_check   - one check one minute after deploy: right version and error rate under the limit
  canary         - Receipts Canary, default (any bad sample with enough traffic fails)
  canary_tol2    - Receipts Canary with fail_after_consecutive=2 (ignores a single-minute blip)

The rollout decision is taken at minute 30: OK (promote), FAILED (roll back) or PENDING
(not yet verified, so don't promote). Canary limits: window 15 min, min 500 requests,
error rate ≤ 1%, p95 ≤ 400 ms.

Run: python3 bench/canary_bench.py
"""

import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from receipts.canary import FAILED, PENDING, VERIFIED, decide  # noqa: E402

MINUTES, SEEDS = 30, 20
CFG = {"min_requests": 500, "window_minutes": 15, "checks": []}
LIMITS = {"err": 1.0, "p95": 400}

# name: (actually good?, description, generator(minute, rng) -> (traffic, err %, p95 ms, serving_new))
SCENARIOS = {
    "healthy":           (True,  "Steady traffic, low errors",
                          lambda m, r: (200, max(0, r.gauss(0.2, 0.1)), r.gauss(200, 20), True)),
    "healthy_blip":      (True,  "Healthy, with one bad minute (3% errors at minute 8)",
                          lambda m, r: (200, 3.0 if m == 8 else max(0, r.gauss(0.2, 0.1)), r.gauss(200, 20), True)),
    "healthy_quiet":     (True,  "Healthy but low traffic (10 req/min)",
                          lambda m, r: (10, max(0, r.gauss(0.2, 0.1)), r.gauss(200, 20), True)),
    "error_spike":       (False, "Errors jump to ~8% right after deploy",
                          lambda m, r: (200, max(0, r.gauss(8, 1)), r.gauss(220, 20), True)),
    "not_rolled_out":    (False, "Deploy 'succeeded' but the old version is still serving",
                          lambda m, r: (200, max(0, r.gauss(0.2, 0.1)), r.gauss(200, 20), False)),
    "delayed_failure":   (False, "Fine at first, errors climb from minute 6 (e.g. memory leak)",
                          lambda m, r: (200, max(0, r.gauss(0.2, 0.1)) + max(0, (m - 6) * 0.6), r.gauss(210, 20), True)),
    "latency_creep":     (False, "p95 latency creeps up ~25 ms/min, over 400 ms by minute ~8",
                          lambda m, r: (200, max(0, r.gauss(0.3, 0.1)), 200 + 25 * m + r.gauss(0, 10), True)),
    "partial_failure":   (False, "A share of requests fail on the new version (~2.5% errors)",
                          lambda m, r: (200, max(0, r.gauss(2.5, 0.5)), r.gauss(230, 20), True)),
    "late_crash":        (False, "Fine for 20 min, then crashes (outside a 15-min window)",
                          lambda m, r: (200, max(0, r.gauss(0.2, 0.1)) if m < 20 else 40.0, r.gauss(200, 20), True)),
}


def samples_for(gen, seed):
    rng = random.Random(seed)
    total, out = 0, []
    for m in range(1, MINUTES + 1):
        traffic, err, p95, new = gen(m, rng)
        total += traffic
        out.append({"t": m * 60.0, "traffic": total, "checks": [
            {"name": "serving new version", "ok": bool(new)},
            {"name": "error rate %", "ok": err <= LIMITS["err"]},
            {"name": "p95 latency ms", "ok": p95 <= LIMITS["p95"]},
        ], "_m": m})
    return out


def decide_ci_only(samples):
    return "OK", 0


def decide_health_check(samples):
    s = samples[0]  # one check, one minute after deploy
    return ("OK" if all(c["ok"] for c in s["checks"]) else "FAILED"), 1


def decide_canary(samples, fail_after=1):
    cfg = dict(CFG, fail_after_consecutive=fail_after)
    for i in range(len(samples)):  # replay minute by minute; stop at the first final verdict
        state, _ = decide(cfg, samples[: i + 1])
        if state != PENDING:
            return {"VERIFIED": "OK", "FAILED": "FAILED"}[state], samples[i]["_m"]
    return "PENDING", None


DECIDERS = {"ci_only": decide_ci_only, "health_check": decide_health_check,
            "canary": decide_canary, "canary_tol2": lambda s: decide_canary(s, fail_after=2)}


def main():
    rows = []
    for name, (good, desc, gen) in SCENARIOS.items():
        for seed in range(SEEDS):
            s = samples_for(gen, seed)
            row = {"scenario": name, "good": good, "seed": seed}
            for d, fn in DECIDERS.items():
                row[d], row[d + "_minute"] = fn(s)
            rows.append(row)

    def correct(r, d):
        # Good deploy: OK or PENDING are acceptable (PENDING = safe, just slower). Bad deploy: must not be OK.
        return r[d] != "FAILED" if r["good"] else r[d] != "OK"

    summary = {}
    bad = [r for r in rows if not r["good"]]
    good = [r for r in rows if r["good"]]
    for d in DECIDERS:
        caught = [r for r in bad if r[d] == "FAILED"]
        held = [r for r in bad if r[d] == "PENDING"]
        promoted_bad = [r for r in bad if r[d] == "OK"]
        false_fail = [r for r in good if r[d] == "FAILED"]
        mins = [r[d + "_minute"] for r in caught if r[d + "_minute"]]
        summary[d] = {
            "bad_deploys": len(bad), "bad_caught": len(caught), "bad_held_pending": len(held),
            "bad_promoted": len(promoted_bad), "bad_promoted_rate": round(len(promoted_bad) / len(bad), 3),
            "good_deploys": len(good), "good_wrongly_failed": len(false_fail),
            "good_wrongly_failed_rate": round(len(false_fail) / len(good), 3),
            "median_minutes_to_catch": sorted(mins)[len(mins) // 2] if mins else None,
        }
    by_scenario = {n: {d: sum(correct(r, d) for r in rows if r["scenario"] == n) / SEEDS for d in DECIDERS}
                   for n in SCENARIOS}
    out = {"benchmark": "Canary benchmark v0.1 (simulated deploys)", "seeds_per_scenario": SEEDS,
           "limits": {**LIMITS, **CFG}, "scenarios": {n: {"good": g, "description": d} for n, (g, d, _) in SCENARIOS.items()},
           "summary": summary, "correct_rate_by_scenario": by_scenario}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "canary_results.json"), "w"), indent=2)

    print(f"{len(bad)} bad deploys, {len(good)} good deploys ({SEEDS} seeds each)\n")
    print(f"{'decider':14} {'bad promoted':>14} {'bad caught':>11} {'good failed':>12} {'median min to catch':>20}")
    for d, s in summary.items():
        print(f"{d:14} {s['bad_promoted']:>5}/{s['bad_deploys']} {s['bad_promoted_rate']*100:5.1f}%  {s['bad_caught']:>5}/{s['bad_deploys']}  "
              f"{s['good_wrongly_failed']:>4}/{s['good_deploys']} {s['good_wrongly_failed_rate']*100:5.1f}%  {str(s['median_minutes_to_catch']):>10}")
    print("\nCorrect decisions by scenario:")
    print(f"{'scenario':17} " + " ".join(f"{d:>13}" for d in DECIDERS))
    for n, v in by_scenario.items():
        print(f"{n:17} " + " ".join(f"{v[d]*100:12.0f}%" for d in DECIDERS))


if __name__ == "__main__":
    main()
