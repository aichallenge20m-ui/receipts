"""Run the contract against the real world and produce a receipt."""

import hashlib
import json
import os
import subprocess
import time

from . import claims as claims_mod
from . import contract as ct
from . import signing
from .state import RECEIPTS_DIR, diff, matches, snapshot

TAIL = 1200


def run_check(check, root, timeout):
    start = time.time()
    cmd = check["run"]
    env = None
    if "{holdout}" in cmd:
        hd = ct.holdout_dir(root)
        if not os.path.isdir(hd):
            return {"name": check["name"], "run": cmd, "exit_code": 127, "passed": False, "seconds": 0,
                    "output_tail": "Hidden tests are missing from this machine; re-run `receipts init --holdout`."}
        cmd = cmd.replace("{holdout}", hd)
        env = {**os.environ, "PYTHONPATH": root + os.pathsep + os.environ.get("PYTHONPATH", "")}
    try:
        proc = subprocess.run(
            cmd, shell=True, cwd=root, capture_output=True, text=True,
            timeout=check.get("timeout", timeout), env=env,
        )
        code, out = proc.returncode, (proc.stdout + proc.stderr)
    except subprocess.TimeoutExpired as e:
        code = 124
        out = ((e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")) + "\n[timed out]"
    expect = check.get("expect_exit", 0)
    if env is not None:
        out = "[hidden test output withheld from the receipt]"
    return {
        "name": check["name"], "run": check["run"], "exit_code": code,
        "passed": code == expect, "seconds": round(time.time() - start, 2),
        "output_tail": out[-TAIL:],
    }


COMMITTED_CONTRACT = "receipts.contract.json"


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout


def _base_context(root, base):
    """CI mode: the contract comes from the base branch, so a PR can't weaken it."""
    problems = []
    try:
        _git(root, "rev-parse", "--verify", base + "^{commit}")
    except subprocess.CalledProcessError:
        raise SystemExit(f"receipts: base ref '{base}' not found (fetch it first, e.g. fetch-depth: 0)")
    try:
        contract = json.loads(_git(root, "show", f"{base}:{COMMITTED_CONTRACT}"))
        source = f"{base}:{COMMITTED_CONTRACT}"
    except (subprocess.CalledProcessError, ValueError):
        contract = ct.draft("pull request", ct.detect_checks(root))
        source = "auto-detected (commit receipts.contract.json to the base branch to pin it)"
    out = _git(root, "diff", "--name-status", "--no-renames", "-z", base).decode()
    parts = [p for p in out.split("\0") if p]
    changes = {"added": [], "modified": [], "deleted": []}
    for status, path in zip(parts[0::2], parts[1::2]):
        key = {"A": "added", "D": "deleted"}.get(status[0], "modified")
        changes[key].append(path)
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
    changes["added"] += [u for u in untracked if u]
    from .state import _is_junk
    changes = {k: sorted(p for p in v if not _is_junk(p)) for k, v in changes.items()}
    if COMMITTED_CONTRACT in changes["modified"] + changes["deleted"]:
        problems.append(f"{COMMITTED_CONTRACT} was changed in this branch; the base branch's version was used.")
    return contract, changes, problems, source


def _local_context(root):
    _, contract_path, baseline_path = ct.paths(root)
    if not os.path.exists(contract_path) or not os.path.exists(baseline_path):
        return None
    contract = ct.load_json(contract_path)
    baseline = ct.load_json(baseline_path)
    lock = ct.read_lock(root)
    c_hash, b_hash = ct.canonical_hash(contract), ct.canonical_hash(baseline)
    tampered = []
    if lock is None:
        tampered.append("No lock found outside the repo; the contract was never approved here.")
    else:
        if lock["contract_sha256"] != c_hash:
            tampered.append("contract.json changed after it was locked.")
        if lock["baseline_sha256"] != b_hash:
            tampered.append("baseline.json changed after it was locked.")
    return contract, diff(baseline["files"], snapshot(root)), tampered, "local lock"


def verify(root, claim_text="", strict=False, timeout=600, base=None, sign=True):
    problems, fixes = [], []

    # 1. Integrity: was the contract or baseline changed after the human locked it?
    if base:
        contract, changes, notes, source = _base_context(root, base)
        tampered = []
        problems += notes
    else:
        ctx = _local_context(root)
        if ctx is None:
            return {"verdict": "NO_CONTRACT", "exit": 2,
                    "problems": ["No contract found. Run `receipts init` before the agent starts."]}
        contract, changes, tampered, source = ctx
        problems += tampered
    c_hash = ct.canonical_hash(contract)

    # 2. What actually changed on disk.
    touched = changes["added"] + changes["modified"] + changes["deleted"]

    scope = contract.get("scope", {})
    allowed, protected = scope.get("allowed", ["**"]), scope.get("protected", [])
    out_of_scope = [p for p in touched if not matches(p, allowed)]
    # Protected = files that existed at baseline and match a protected pattern.
    # New test files are fine; editing or deleting existing ones is not.
    protected_hits = [p for p in changes["modified"] + changes["deleted"] if matches(p, protected)]

    if out_of_scope:
        problems.append(f"{len(out_of_scope)} file(s) changed outside the allowed scope.")
        fixes.append("Revert changes outside scope: " + ", ".join(out_of_scope[:10]))
    if protected_hits:
        problems.append(f"{len(protected_hits)} protected file(s) were edited or deleted (tests/CI).")
        fixes.append("Restore protected files and fix the code instead: " + ", ".join(protected_hits[:10]))
    if contract.get("require_change", True) and not touched:
        problems.append("No files changed since the baseline, but the task requires a change.")
        fixes.append("Make the change the task asks for; nothing has been modified yet.")

    # 3. Run every check ourselves.
    results = [run_check(c, root, timeout) for c in contract.get("checks", [])]
    for r in results:
        if not r["passed"]:
            problems.append(f"Check '{r['name']}' failed (`{r['run']}` exited {r['exit_code']}).")
            if "{holdout}" in r["run"]:
                # Don't leak hidden test contents back to the agent.
                fixes.append("Hidden tests failed. Your change may only work for the visible test cases "
                             "(e.g. hardcoded answers). Implement the general behaviour the task asks for.")
            else:
                fixes.append(f"Make `{r['run']}` pass. Last output:\n{r['output_tail'][-400:].strip()}")
    if not results:
        problems.append("The contract has no checks, so nothing can be proven.")

    core_ok = not problems

    # 4. Match the agent's own claims to the evidence (a canary receipt can back deploy claims).
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                text=True, check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        commit = ""
    from . import canary as canary_mod
    canary = canary_mod.for_commit(root, commit)
    judged = claims_mod.judge(claims_mod.extract(claim_text), results, changes, core_ok, canary=canary)
    false_claims = [c for c in judged if c["status"] == "false"]
    unproven = [c for c in judged if c["status"] == "no_evidence"]
    for c in false_claims:
        fixes.append(f"Your claim is false: \"{c['text']}\" ({c['evidence']})")

    if tampered:
        verdict, code = "TAMPERED", 2
    elif problems or false_claims:
        verdict, code = "NOT_DONE", 1
    elif unproven and strict:
        verdict, code = "UNPROVEN", 1
    elif unproven:
        verdict, code = "DONE_WITH_UNPROVEN_CLAIMS", 0
    else:
        verdict, code = "DONE", 0

    receipt = {
        "receipts_version": 1,
        "task": contract.get("task"),
        "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "verdict": verdict,
        "exit": code,
        "contract_sha256": c_hash,
        "contract_source": source,
        "commit": commit,
        "changes": changes,
        "checks": results,
        "claims": judged,
        "problems": problems,
        "fixes_for_agent": fixes,
    }
    body = json.dumps(receipt, sort_keys=True).encode()
    receipt["id"] = hashlib.sha256(body).hexdigest()[:8]
    if sign:
        signing.sign(receipt)

    hist = os.path.join(root, RECEIPTS_DIR, "history")
    os.makedirs(hist, exist_ok=True)
    for path in (os.path.join(hist, f"{time.strftime('%Y%m%d-%H%M%S')}-{receipt['id']}.json"),
                 os.path.join(root, RECEIPTS_DIR, "latest.json")):
        with open(path, "w") as fh:
            json.dump(receipt, fh, indent=2)
    return receipt


ICON = {"proven": "✅", "false": "❌", "no_evidence": "⚠️"}
VERDICT_LINE = {
    "DONE": "✅ DONE: every claim is backed by evidence",
    "DONE_WITH_UNPROVEN_CLAIMS": "✅ DONE (checks pass), but some claims have no evidence",
    "UNPROVEN": "⚠️ UNPROVEN: checks pass, but some claims have no evidence (strict mode)",
    "NOT_DONE": "❌ NOT DONE: send this back to the agent",
    "TAMPERED": "🚫 TAMPERED: the locked contract or baseline was changed",
    "NO_CONTRACT": "⚠️ NO CONTRACT",
}


def render(r):
    if r["verdict"] == "NO_CONTRACT":
        return "⚠️ NO CONTRACT\n" + "\n".join(r["problems"])
    ch = r["changes"]
    lines = [
        f"RECEIPT #{r['id']} · task: {r['task']}",
        f"contract {r['contract_sha256'][:12]} ({r.get('contract_source', 'local lock')}) · {r['verified_at']}",
        "",
        f"Changed: {len(ch['added'])} added, {len(ch['modified'])} modified, {len(ch['deleted'])} deleted",
        "",
        "Checks (run by Receipts, not the agent):",
    ]
    for c in r["checks"]:
        lines.append(f"  {'✅' if c['passed'] else '❌'} {c['name']}: `{c['run']}` → exit {c['exit_code']} ({c['seconds']}s)")
    if r["claims"]:
        lines += ["", "Agent's claims:"]
        for c in r["claims"]:
            lines.append(f"  {ICON[c['status']]} \"{c['text']}\"")
            lines.append(f"      {c['evidence']}")
    if r["problems"]:
        lines += ["", "Problems:"] + [f"  • {p}" for p in r["problems"]]
    lines += ["", f"Verdict: {VERDICT_LINE[r['verdict']]}"]
    if r.get("signature"):
        lines.append(f"Signed: {r['signature']['alg']} · check with `receipts check .receipts/latest.json`")
    if r["fixes_for_agent"] and r["verdict"] in ("NOT_DONE", "UNPROVEN"):
        lines += ["", "Feedback for the agent:"] + [f"  {i+1}. {f}" for i, f in enumerate(r["fixes_for_agent"])]
    return "\n".join(lines)
