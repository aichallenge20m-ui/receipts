"""Canary Receipts: is the new version actually serving traffic, and is it healthy?

A CI receipt proves the checks passed before deploy. A canary receipt proves what happened after:
the new version is live, enough traffic has hit it to judge, and every agreed metric stayed
within its limit for the whole window. Until there's enough traffic, the honest answer is
"deployed, not yet verified".

Contract block (in .receipts/contract.json or receipts.contract.json, or --config FILE):

  "canary": {
    "min_requests": 500,          # don't judge health on less traffic than this
    "window_minutes": 15,         # metrics must stay healthy this long
    "fail_after_consecutive": 1,  # optional: bad samples in a row before failing (2 ignores a one-off blip)
    "interval_seconds": 60,       # sampling interval for --watch
    "traffic": {"run": "<command printing the request count for {version}>"},
    "checks": [
      {"name": "serving new version", "run": "curl -s https://x/version", "expect": "{version}"},
      {"name": "error rate %", "run": "<query>", "max": 1.0},
      {"name": "p95 latency ms", "run": "<query>", "max": 400}
    ]
  }

Every command is a shell command that prints something, so it works with any monitoring tool.
Samples are stored in .receipts/canary/<version>.json, so repeated runs (e.g. from a CI cron)
build up the window; --watch samples in a loop until the result is decided.
"""

import glob
import hashlib
import json
import os
import re
import subprocess
import time

from . import signing
from .state import RECEIPTS_DIR

PENDING, VERIFIED, FAILED = "DEPLOYED_NOT_VERIFIED", "VERIFIED", "FAILED"
LABEL = {
    PENDING: "⏳ Deployed, not yet verified",
    VERIFIED: "✅ Verified: serving traffic and healthy for the full window",
    FAILED: "❌ Failed: recommend rolling back",
}
NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def load_config(root, config_path=None, config_ref=None):
    if config_ref:  # read limits from e.g. main, so a deploy can't loosen its own thresholds
        try:
            blob = subprocess.run(["git", "show", f"{config_ref}:receipts.contract.json"], cwd=root,
                                  capture_output=True, check=True).stdout
            cfg = json.loads(blob).get("canary")
        except (subprocess.CalledProcessError, ValueError):
            cfg = None
        if not cfg:
            raise SystemExit(f"receipts: no canary block in {config_ref}:receipts.contract.json")
        return cfg, f"{config_ref}:receipts.contract.json"
    candidates = [config_path] if config_path else [
        os.path.join(root, RECEIPTS_DIR, "contract.json"), os.path.join(root, "receipts.contract.json")]
    for path in candidates:
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            cfg = data.get("canary", data if "checks" in data and "traffic" in data else None)
            if cfg:
                return cfg, path
    raise SystemExit("receipts: no canary config found. Add a \"canary\" block to your contract or pass --config.")


def _run(cmd, version, root, timeout=60):
    cmd = cmd.replace("{version}", version)
    try:
        p = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def _number(text):
    m = NUM.search(text or "")
    return float(m.group()) if m else None


def sample(cfg, version, root):
    """Take one observation of traffic and every check."""
    code, out, err = _run(cfg["traffic"]["run"], version, root)
    traffic = _number(out) if code == 0 else None
    checks = []
    for c in cfg.get("checks", []):
        code, out, err = _run(c["run"], version, root)
        res = {"name": c["name"], "value": out[:200], "ok": False, "detail": ""}
        if code != 0:
            res["detail"] = f"command failed (exit {code}): {err[:120]}"
        elif "expect" in c:
            want = str(c["expect"]).replace("{version}", version)
            res["ok"] = want in out
            res["detail"] = f"expected '{want}'" if not res["ok"] else f"found '{want}'"
        else:
            val = _number(out)
            res["value"] = val
            if val is None:
                res["detail"] = f"no number in output: {out[:80]!r}"
            elif "max" in c and val > c["max"]:
                res["detail"] = f"{val:g} is over the limit of {c['max']:g}"
            elif "min" in c and val < c["min"]:
                res["detail"] = f"{val:g} is under the minimum of {c['min']:g}"
            else:
                res["ok"] = True
                lim = f" ≤ {c['max']:g}" if "max" in c else f" ≥ {c['min']:g}" if "min" in c else ""
                res["detail"] = f"{val:g}{lim}"
        checks.append(res)
    return {"t": time.time(), "traffic": traffic, "checks": checks}


def decide(cfg, samples):
    """Turn the sample history into a state. Never says VERIFIED on too little data."""
    min_req = cfg.get("min_requests", 100)
    window = cfg.get("window_minutes", 15) * 60
    judged = [s for s in samples if (s["traffic"] or 0) >= min_req]
    if not judged:
        last = samples[-1]["traffic"] if samples else None
        return PENDING, f"Traffic {last if last is not None else 'unknown'} is below the {min_req} requests needed to judge."
    # Fail on `fail_after_consecutive` bad samples in a row (default 1: any bad sample fails).
    need, run, first_bad = max(1, int(cfg.get("fail_after_consecutive", 1))), 0, None
    for s in judged:
        if all(c["ok"] for c in s["checks"]):
            run, first_bad = 0, None
            continue
        run += 1
        first_bad = first_bad or s
        if run >= need:
            failing = [c for c in first_bad["checks"] if not c["ok"]]
            return FAILED, "; ".join(f"{c['name']}: {c.get('detail', 'failed')}" for c in failing)
    span = judged[-1]["t"] - judged[0]["t"]
    if span >= window:
        dur = f"{span / 60:.1f} min" if span >= 60 else f"{span:.0f} s"
        return VERIFIED, f"Healthy across {len(judged)} samples over {dur} with ≥{min_req} requests."
    return PENDING, (f"Healthy so far ({len(judged)} sample(s), {span / 60:.1f} of {window / 60:g} min). "
                     "Waiting for the full window.")


def _history_path(root, version):
    safe = re.sub(r"[^\w.-]", "_", version)
    return os.path.join(root, RECEIPTS_DIR, "canary", safe + ".json")


def _ci_receipt(root, version):
    """Find the CI receipt for this commit so the two receipts form a chain."""
    for path in sorted(glob.glob(os.path.join(root, RECEIPTS_DIR, "history", "*.json")), reverse=True):
        try:
            r = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        commit = r.get("commit") or ""
        if commit and (commit.startswith(version) or version.startswith(commit[:7])):
            return {"id": r.get("id"), "verdict": r.get("verdict"), "commit": commit}
    return None


def run(root, version, config_path=None, watch=False, max_wait_minutes=None, sleep=time.sleep, out=None,
        config_ref=None):
    cfg, source = load_config(root, config_path, config_ref)
    path = _history_path(root, version)
    history = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"version": version, "samples": []}
    interval = cfg.get("interval_seconds", 60)
    deadline = time.time() + 60 * (max_wait_minutes if max_wait_minutes is not None
                                   else cfg.get("window_minutes", 15) * 3)
    while True:
        s = sample(cfg, version, root)
        history["samples"].append(s)
        state, why = decide(cfg, history["samples"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(history, open(path, "w", encoding="utf-8"), indent=2)
        if out:
            out(f"[{time.strftime('%H:%M:%S')}] traffic={s['traffic']} → {LABEL[state]}")
        if not watch or state != PENDING or time.time() + interval > deadline:
            break
        sleep(interval)

    receipt = {
        "receipts_version": 1, "kind": "canary", "version": version, "state": state, "reason": why,
        "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "config_source": source if config_ref else os.path.relpath(source, root),
        "config_sha256": hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest(),
        "limits": {"min_requests": cfg.get("min_requests", 100), "window_minutes": cfg.get("window_minutes", 15),
                   "checks": [{k: v for k, v in c.items() if k != "run"} for c in cfg.get("checks", [])]},
        "samples": len(history["samples"]), "last_sample": history["samples"][-1],
        "ci_receipt": _ci_receipt(root, version),
        "exit": {VERIFIED: 0, PENDING: 3, FAILED: 1}[state],
    }
    receipt["id"] = hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()[:8]
    signing.sign(receipt)
    json.dump(receipt, open(os.path.join(os.path.dirname(path), "latest.json"), "w", encoding="utf-8"), indent=2)
    json.dump(receipt, open(path[:-5] + ".receipt.json", "w", encoding="utf-8"), indent=2)
    return receipt


def render(r):
    lines = [f"CANARY RECEIPT #{r['id']} · version {r['version']}", ""]
    ci = r.get("ci_receipt")
    lines.append(f"CI receipt: #{ci['id']} {ci['verdict']}" if ci else "CI receipt: none found for this version")
    s = r["last_sample"]
    lim = r["limits"]
    t = s["traffic"]
    lines += ["", f"Traffic: {('%g' % t) if t is not None else 'unknown'} requests (need ≥ {lim['min_requests']}) · window {lim['window_minutes']:g} min "
                  f"· {r['samples']} sample(s)", "", "Checks:"]
    for c in s["checks"]:
        lines.append(f"  {'✅' if c['ok'] else '❌'} {c['name']}: {c['detail']}")
    lines += ["", f"State: {LABEL[r['state']]}", f"  {r['reason']}",
              f"Signed: {r['signature']['alg']} · check with `receipts check .receipts/canary/latest.json`"]
    return "\n".join(lines)


def for_commit(root, commit):
    """Newest validly signed canary receipt whose version matches this commit (full or short sha)."""
    if not commit:
        return None
    best = None
    for path in glob.glob(os.path.join(root, RECEIPTS_DIR, "canary", "*.receipt.json")):
        try:
            r = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        v = r.get("version", "")
        if len(v) >= 7 and (commit.startswith(v) or v.startswith(commit)) and signing.check(r)[0]:
            if best is None or r["verified_at"] > best["verified_at"]:
                best = r
    return best
