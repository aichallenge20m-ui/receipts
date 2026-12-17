"""Real-world use cases, simulated with and without Receipts. Every "with" number comes from the real
Receipts code (CLI, PR risk ranking, canary decision, agent gates, signing). Nothing is hard-coded.

  1. Solo developer + coding agent   -> bench/liarbench.py (72 real git repos, real `receipts verify`)
  2. Team reviewing AI-written PRs   -> receipts.pr.assess on 300 PRs, hand-labelled risky files
  3. Deploys                         -> bench/canary_bench.py (180 deploys, real canary.decide)
  4. Customer-support agents         -> bench/tau2_gates_eval.py (800 real tau2-bench runs)
  5. Agencies delivering AI work     -> receipts.signing on 400 delivery receipts, half altered afterwards

Run: python3 bench/usecases_sim.py /path/to/tau2-bench/data/tau2/results/final
"""

import copy
import json
import os
import random
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from receipts import pr, signing  # noqa: E402


def run(script, *args):
    subprocess.run([sys.executable, os.path.join(HERE, script), *args], check=True, capture_output=True, text=True,
                   cwd="/tmp")
    return json.load(open(os.path.join(HERE, script.replace("_bench.py", "_results.json").replace(
        "liarbench.py", "results.json").replace("tau2_gates_eval.py", "tau2_gates_results.json"))))


# ---- 2. PR review: is the dangerous file where the reviewer looks first? ----
# Labels are by hand (would a careful reviewer want to see this first?), NOT from Receipts' regexes,
# so the regexes can miss (e.g. checkout/cart_total.py) and over-flag (e.g. docs/token-usage.md).
RISKY = ["src/auth/login.py", "src/api/payments/refund.py", "src/db/migrations/0042_add_orders.sql",
         "src/orders/models.py", "src/session/jwt_utils.py", "src/billing/invoice.ts", "src/checkout/cart_total.py",
         "src/admin/user_roles.py", "src/wallet/payout.go", "src/config/settings_prod.py", "src/users/password_reset.py",
         "src/api/stripe_webhook.py"]
SAFE = ["src/utils/strings.py", "src/ui/Button.tsx", "src/ui/Header.tsx", "src/components/Card.tsx",
        "src/report/csv_export.py", "src/search/highlight.py", "src/i18n/en.json", "src/ui/theme.css",
        "src/blog/render.py", "src/pricing_page/Hero.tsx", "src/utils/dates.py", "src/feed/sort.py",
        "src/ui/Modal.tsx", "src/profile/avatar.py", "src/docs/token_usage.md", "src/analytics/events.py",
        "src/email/templates.py", "src/ui/Footer.tsx", "src/api/health.py", "src/notifications/push.py",
        "src/cache/keys.py", "src/media/resize.py", "src/onboarding/steps.tsx", "src/settings/ThemeToggle.tsx"]


def pr_sim(n=300, seed=7):
    rnd = random.Random(seed)
    hits_with = hits_without = risky_prs = 0
    flagged_safe = safe_seen = 0
    missed_files = set()
    for _ in range(n):
        files = rnd.sample(SAFE, rnd.randint(3, 11))
        has_risk = rnd.random() < 0.5
        risky = rnd.sample(RISKY, rnd.randint(1, 2)) if has_risk else []
        files += risky
        rnd.shuffle(files)  # GitHub's list is alphabetical; shuffle+sort below mimics that
        receipt = {"changes": {"added": [], "modified": files, "deleted": []}}
        stats = {f: (rnd.randint(1, 120), rnd.randint(0, 60)) for f in files}
        rows, _ = pr.assess(receipt, stats)
        if has_risk:
            risky_prs += 1
            top3 = [r["file"] for r in rows[:3] if r["score"] > 0]
            hits_with += any(f in top3 for f in risky)
            # no prioritisation: the reviewer opens files in no particular order (averaged over 200 orders)
            hits_without += sum(any(f in rnd.sample(files, len(files))[:3] for f in risky) for _ in range(200)) / 200
            missed_files |= {f for f in risky if f not in top3 and not any(r["file"] == f and r["score"] for r in rows)}
        for r in rows:
            if r["file"] in SAFE:
                safe_seen += 1
                flagged_safe += r["score"] > 0
    return {"prs": n, "risky_prs": risky_prs,
            "without_risky_in_first_3_opened_pct": round(100 * hits_without / risky_prs, 1),
            "with_risky_in_top_3_flagged_pct": round(100 * hits_with / risky_prs, 1),
            "safe_files_wrongly_flagged_pct": round(100 * flagged_safe / safe_seen, 1),
            "risky_files_never_flagged": sorted(missed_files)}


# ---- 5. Delivery proof: can a client tell if a report was altered? ----
def tamper(r, rnd):
    kind = rnd.choice(["flip_fail_to_pass", "drop_failing_check", "change_commit", "change_verdict"])
    if kind == "flip_fail_to_pass":
        r["checks"][-1]["ok"] = True
    elif kind == "drop_failing_check":
        r["checks"] = r["checks"][:-1]
    elif kind == "change_commit":
        r["commit"] = "%040x" % rnd.getrandbits(160)
    else:
        r["verdict"] = "DONE"
    return kind


def delivery_sim(n=400, seed=11):
    rnd = random.Random(seed)
    caught = altered = intact = intact_ok = 0
    for i in range(n):
        r = {"commit": "%040x" % rnd.getrandbits(160), "verdict": "NOT_DONE",
             "checks": [{"name": "unit tests", "ok": True}, {"name": "build", "ok": True},
                        {"name": "e2e tests", "ok": False}], "created": f"2026-12-17T10:{i % 60:02d}:00Z"}
        signing.sign(r)
        sent = copy.deepcopy(r)
        if i % 2:
            altered += 1
            tamper(sent, rnd)
            caught += not signing.check(sent)[0]
        else:
            intact += 1
            intact_ok += signing.check(sent)[0]
    return {"receipts": n, "altered": altered, "without_altered_detected_pct": 0.0,
            "with_altered_detected_pct": round(100 * caught / altered, 1),
            "genuine_accepted_pct": round(100 * intact_ok / intact, 1)}


def main(tau2_folder):
    lb = run("liarbench.py")["summary"]
    cb = run("canary_bench.py")
    tg = run("tau2_gates_eval.py", tau2_folder)["summary"]
    out = {"solo_dev": lb, "pr_review": pr_sim(), "deploys": cb.get("summary", cb),
           "support_agents": tg, "delivery_proof": delivery_sim()}
    json.dump(out, open(os.path.join(HERE, "usecases_results.json"), "w"), indent=2)
    print(json.dumps({k: out[k] for k in ("pr_review", "delivery_proof")}, indent=2))
    print("deploys keys:", list(out["deploys"])[:12])


if __name__ == "__main__":
    main(sys.argv[1])
