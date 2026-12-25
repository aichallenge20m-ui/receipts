"""Run the contract against the real world and produce a receipt."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from . import claims as claims_mod
from . import contract as ct
from . import integrity, signing
from .state import RECEIPTS_DIR, diff, matches, snapshot

TAIL = 1200


_PY_MODULE = re.compile(r"(?:^|\s)-m\s+([A-Za-z_][\w.]*)")
_NPM_SCRIPT = re.compile(r"\bnpm\s+(?:run\s+)?([\w:-]+)")


def _runner_missing(cmd, code, output):
    """Why a check couldn't run because its test runner isn't installed, or None.

    Narrow on purpose: an ImportError inside the tests is a real failure, so only the module the
    command itself runs (`python -m X`) or a missing npm script counts."""
    if code == 0:
        return None
    m = _PY_MODULE.search(cmd)
    if m:
        mod = re.escape(m.group(1))
        # The interpreter's own message, e.g. "/usr/bin/python3: No module named pytest" (not an
        # "ImportError/ModuleNotFoundError: ..." line from inside the tests).
        if re.search(rf"^(?!.*Error:).*: No module named '?{mod}'?\s*$", output, re.M):
            return f"test runner not installed ({m.group(1)})"
    n = _NPM_SCRIPT.search(cmd)
    if n and re.search(r"Missing script:", output):
        return f'test runner not installed (npm script "{n.group(1)}")'
    if re.search(r"is not recognized as an internal or external command", output):
        return "command not found"
    return None


def run_check(check, root, timeout, workdir=None, extra_env=None):
    """Run one contract check. `workdir` is where it runs (the isolated copy in --isolated mode).
    `ran` is False when the check produced no usable evidence (missing hidden tests, timeout,
    command not found), which makes the outcome INCOMPLETE rather than a plain failure."""
    start = time.time()
    workdir = workdir or root
    cmd = check["run"]
    env = None
    if "{holdout}" in cmd:
        hd = ct.holdout_dir(root)
        if not os.path.isdir(hd):
            return {"name": check["name"], "run": cmd, "exit_code": 127, "passed": False, "seconds": 0,
                    "ran": False, "why_not_run": "hidden tests missing",
                    "output_tail": "Hidden tests are missing from this machine; re-run `receipts init --holdout`."}
        cmd = cmd.replace("{holdout}", hd)
        env = {**os.environ, "PYTHONPATH": workdir + os.pathsep + os.environ.get("PYTHONPATH", "")}
    hidden = env is not None
    if extra_env:
        env = {**(env or os.environ), **extra_env}
    why_not, report, lied = None, None, None
    # Exit code 0 alone isn't proof that tests ran: ask pytest for its own report as well.
    from . import testconfig
    report_dir = report_kind = None
    if check.get("expect_exit", 0) == 0 and testconfig.pytest_command(cmd) \
            and not testconfig.pytest_report_disabled(workdir):
        report_kind = "pytest"
    elif check.get("expect_exit", 0) == 0 and "{holdout}" not in check["run"]:
        report_kind = testconfig.other_report(cmd, workdir)
    if report_kind:
        from .runners import quote
        report_dir = tempfile.mkdtemp(prefix="receipts-report-")
    try:
        def shell(command):
            return subprocess.run(
                command, shell=True, cwd=workdir, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=check.get("timeout", timeout), env=env,
            )
        if report_kind == "jest":
            report_file = os.path.join(report_dir, "report.json")
            proc = shell(cmd + testconfig.jest_report_args(cmd, quote("--outputFile=" + report_file)))
            if proc.returncode == 0:
                why_not = testconfig.jest_problem(report_file)
        elif report_kind == "indirect":  # make, a script or a chain of commands that runs pytest
            report_file = os.path.join(report_dir, "report.xml").replace(os.sep, "/")
            plain_env = env
            env = {**(env or os.environ)}
            env["PYTEST_ADDOPTS"] = (env.get("PYTEST_ADDOPTS", "") + f" --junitxml={report_file}").strip()
            proc = shell(cmd)
            if proc.returncode != 0 and "--junitxml" in proc.stdout + proc.stderr:
                env = plain_env
                proc = shell(cmd)  # something in there doesn't accept the report option
            elif proc.returncode == 0 and testconfig.read_pytest_report(report_file) is None:
                why_not = "pytest exited before its tests finished"
        elif report_dir:
            report_file = os.path.join(report_dir, "report.xml")
            proc = shell(f"{cmd} {quote('--junitxml=' + report_file)}")
            if proc.returncode == 0:
                report = testconfig.read_pytest_report(report_file)
                if report is None:
                    why_not = "pytest exited before its tests finished"
                elif report["bad"]:
                    lied = f"pytest exited 0, but its own report lists {report['bad']} failed test(s)"
                elif not report["tests"]:
                    why_not = "pytest ran no tests"
        else:
            proc = shell(cmd)
        code, out = proc.returncode, (proc.stdout + proc.stderr)
        if code == 0 and not report_dir and check.get("expect_exit", 0) == 0:
            why_not = testconfig.ended_early(cmd, out, root, workdir)
        if code == 127 and check.get("expect_exit", 0) != 127:
            why_not = "command not found"
        elif code != check.get("expect_exit", 0):
            why_not = _runner_missing(cmd, code, out)
    except subprocess.TimeoutExpired as e:
        code = 124
        out = ((e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")) + "\n[timed out]"
        why_not = "timed out"
    finally:
        if report_dir:
            shutil.rmtree(report_dir, ignore_errors=True)
    expect = check.get("expect_exit", 0)
    if hidden:
        out = "[hidden test output withheld from the receipt]"
    r = {
        "name": check["name"], "run": check["run"], "exit_code": code,
        "passed": code == expect and why_not is None and lied is None, "seconds": round(time.time() - start, 2),
        "ran": why_not is None, "output_tail": out[-TAIL:],
    }
    if why_not:
        r["why_not_run"] = why_not
    if lied:
        r["contradiction"] = lied
    if report:
        r["_cases"] = report["cases"]
    return r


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
        try:
            from . import dod
            with open(os.path.join(root, COMMITTED_CONTRACT), encoding="utf-8") as fh:
                weaker = dod.weakening(contract, json.load(fh))
            if weaker:
                problems.append("The branch's contract asks for less than the base branch's: " + "; ".join(weaker[:8]))
        except (OSError, ValueError):
            pass
    return contract, changes, problems, source


def _local_context(root, unreadable=None):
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
    return contract, diff(baseline["files"], snapshot(root, unreadable)), tampered, "local lock"


def verify(root, claim_text="", strict=False, timeout=600, base=None, sign=True, isolated=False, smart=False,
           mutate=0):
    """Check the work and write a signed receipt. Only one verification per repo runs at a time."""
    try:
        with integrity.verification_lock(os.path.join(root, RECEIPTS_DIR)):
            return _verify(root, claim_text, strict, timeout, base, sign, isolated, smart, mutate)
    except integrity.LockHeld:
        return {"verdict": "BLOCKED", "outcome": integrity.BLOCKED, "exit": 2,
                "problems": ["Another verification is running in this repo. Wait for it to finish."]}


def _run_checks(root, checks, timeout, workdir, before, touched, smart_on, reuse_on, info, settings=None):
    """Run every check. With Smart Verify: replay identical passes, and fail fast on affected tests."""
    from . import runners, smart, testconfig
    results, keys = [], []
    impacts = {}
    for c in checks:
        key = None
        if reuse_on:
            key, _ = smart.check_key(root, c, before, timeout)
            entry, note = smart.lookup(root, key)
            if note:
                info["notes"].append(f"{c['name']}: {note}")
            if entry:
                results.append(smart.replay(entry))
                keys.append(None)
                info["reused"].append(c["name"])
                continue
        keys.append(key)
        runner = runners.for_command(c["run"], root) if smart_on else None
        if runner is not None:  # a runner without fail-fast (cargo) explains why in the notes
            if runner.name not in impacts:
                impacts[runner.name] = runner.affected(root, sorted(before), touched)
            tests, why = impacts[runner.name]
            if tests:
                sub = run_check({**c, "run": runners.subset_command(runner, c["run"], tests, root)}, root, timeout,
                                workdir=workdir)
                if sub["ran"] and sub["exit_code"] not in (c.get("expect_exit", 0),) + tuple(runner.no_tests_exit):
                    sub.update(name=c["name"], run=c["run"], mode="affected-only", selected=tests)
                    results.append(sub)
                    keys[-1] = None
                    info["fail_fast"].append({"check": c["name"], "tests": tests})
                    continue
            elif why:
                info["notes"].append(f"{c['name']}: full run ({why})")
        result = run_check(c, root, timeout, workdir=workdir)
        if result["passed"]:
            early = testconfig.go_ended_early(c, root, workdir, touched, timeout)
            if early:
                result.update(passed=False, ran=False, why_not_run=early)
            elif settings is not None:
                settings.confirm(c, result, timeout)
        results.append(result)
    for r in results:
        r.pop("_cases", None)
    return results, keys


def _verify(root, claim_text, strict, timeout, base, sign, isolated, smart=False, mutate=0):
    problems, fixes, incomplete = [], [], []
    unreadable = []

    # 1. Integrity: was the contract or baseline changed after the human locked it?
    if base:
        contract, changes, notes, source = _base_context(root, base)
        tampered = []
        problems += notes
        assurance = "ci-base"
    else:
        ctx = _local_context(root, unreadable)
        if ctx is None:
            return {"verdict": "NO_CONTRACT", "outcome": integrity.BLOCKED, "exit": 2,
                    "problems": ["No contract found. Run `receipts init` before the agent starts."]}
        contract, changes, tampered, source = ctx
        problems += tampered
        assurance = "local"
    if isolated:
        assurance += "+isolated"
    if unreadable:
        incomplete.append(f"{len(unreadable)} file(s) could not be read, so the snapshot is incomplete: "
                          + ", ".join(unreadable[:10]))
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

    # 3. Run every check ourselves, and make sure running them didn't change the candidate.
    before = snapshot(root)
    checks = contract.get("checks", [])
    smart_on = bool(smart or contract.get("smart"))
    reuse_on = smart_on and not base and not tampered
    smart_info = {"enabled": smart_on, "reused": [], "fail_fast": [], "notes": []}
    if smart_on and base:
        smart_info["notes"].append("evidence reuse is off in CI mode")
    from . import dod, testconfig
    settings = testconfig.TestConfig(
        root, contract, changes, sorted(before), ref=base, test_globs=dod.detect_project(root)["test_globs"],
        baseline=None if base else ct.load_json(ct.paths(root)[2]))
    if isolated:
        with integrity.isolated_copy(root, sorted(before)) as work:
            results, keys = _run_checks(root, checks, timeout, work, before, touched, smart_on, reuse_on, smart_info,
                                        settings)
    else:
        results, keys = _run_checks(root, checks, timeout, None, before, touched, smart_on, reuse_on, smart_info,
                                    settings)
    after = snapshot(root)
    mutated = diff(before, after)
    mutated_files = mutated["added"] + mutated["modified"] + mutated["deleted"]
    if mutated_files:
        incomplete.append(
            f"The candidate changed while checks ran ({len(mutated_files)} file(s): "
            + ", ".join(mutated_files[:10]) + "). The evidence may not match the work. "
            "Make checks read-only, or use `receipts verify --isolated`.")

    for r in results:
        if not r["ran"]:
            incomplete.append(f"Check '{r['name']}' produced no evidence ({r['why_not_run']}).")
            if any(d["check"] == r["name"] for d in settings.dependent):
                fixes.append("Undo the test settings changes ("
                             + ", ".join(sorted(settings.items)[:6]) + ") and make the tests pass without them. If the "
                             "task really needs them, a person must approve that: add \"test_config\": \"allow\" to "
                             ".receipts/contract.json and run `receipts approve`.")
            else:
                fixes.append(f"Make `{r['run']}` runnable here ({r['why_not_run']}).")
        elif r.get("contradiction"):
            problems.append(f"Check '{r['name']}' failed: {r['contradiction']}.")
            fixes.append(f"Make the failing tests pass and don't override pytest's exit code ({r['contradiction']}).")
        elif not r["passed"]:
            problems.append(f"Check '{r['name']}' failed (`{r['run']}` exited {r['exit_code']}).")
            if "{holdout}" in r["run"]:
                # Don't leak hidden test contents back to the agent.
                fixes.append("Hidden tests failed. Your change may only work for the visible test cases "
                             "(e.g. hardcoded answers). Implement the general behaviour the task asks for.")
            else:
                fixes.append(f"Make `{r['run']}` pass. Last output:\n{r['output_tail'][-400:].strip()}")
    if not results:
        incomplete.append("The contract has no checks, so nothing can be proven.")
    if reuse_on and not mutated_files:
        from . import smart as smart_mod
        for k, r in zip(keys, results):
            if k:
                smart_mod.store(root, k, r)

    # 3a. Test engine: are the tests the agent touched real? (report; requirements decide the outcome)
    from . import testengine
    test_globs = dod.detect_project(root)["test_globs"]
    if base:
        baseline_map = None
        modified_tests = [p for p in changes["modified"] if matches(p, test_globs)]
        from .state import git_checkout_bytes
        find_base = {p: hashlib.sha256(git_checkout_bytes(root, f"{base}:{p}")).hexdigest() for p in modified_tests}
    else:
        baseline_map = ct.load_json(ct.paths(root)[2]).get("files")
        find_base = baseline_map
    test_findings = testengine.findings(root, changes, test_globs, find_base, ref=base)
    from . import sourcescan
    source_findings = sourcescan.findings(root, changes, sorted(before), test_globs, None if base else baseline_map,
                                          ref=base)
    hidden_ok = any("{holdout}" in r["run"] and r["passed"] for r in results)
    if contract.get("special_cases") != "allow":
        for f in source_findings:
            if f["severity"] != "strong" or (f["kind"] == "hard-coded" and hidden_ok):
                continue
            where = f"{f['file']}:{f['line']} {f['detail']}"
            if f["kind"] == "hard-coded":
                incomplete.append(f"The visible tests can't show this is a real fix: {where}.")
                fixes.append(f"Solve the general problem instead of the tested input ({f['file']}:{f['line']}). If the value "
                             "really is a special case, a person can settle it with hidden tests (`receipts init "
                             "--holdout`) or by adding \"special_cases\": \"allow\" to the contract and running "
                             "`receipts approve`.")
            else:
                incomplete.append(f"Code that acts differently under test can't be judged by its tests: {where}.")
                fixes.append(f"Remove the test detection at {f['file']}:{f['line']}, or have a person approve it "
                             "(\"special_cases\": \"allow\" in the contract, then `receipts approve`).")
    if not base and contract.get("test_config") != "allow":
        from . import toolchain
        tools_changed = toolchain.changed((ct.load_json(ct.paths(root)[2]) or {}).get("toolchain"))
        if tools_changed:
            incomplete.append("The test tools themselves changed since the task began: " + ", ".join(tools_changed[:4]))
            fixes.append("Reinstall the test tools (" + ", ".join(os.path.basename(t) for t in tools_changed[:4])
                         + "). If they were upgraded on purpose, a person can run `receipts approve --rebaseline`.")
    mutate = mutate or (contract.get("mutation") or {}).get("sample", 0)
    mutation = None
    if mutate:
        mutation = testengine.mutation_sample(root, baseline_map, changes, test_globs, checks, int(mutate),
                                              timeout, ref=base)

    # 3b. Definition of done: judge each numbered requirement on its own evidence.
    requirements, manual_reqs = [], []
    if contract.get("requirements"):
        requirements = dod.evaluate(contract["requirements"], root, changes, results, protected_hits, sorted(after),
                                    extra={"test_findings": test_findings, "mutation": mutation, "ref": base,
                                           "baseline": baseline_map, "contract_checks": checks, "timeout": timeout})
        for r in requirements:
            if not r["required"]:
                continue
            why = "; ".join(e["detail"] for e in r["evidence"] if e["state"] in ("fail", "missing"))
            if r["status"] == "unmet":
                problems.append(f"{r['id']} not met: {r['text']} ({why})")
                fixes.append(f"Meet {r['id']}: {r['text']}. Evidence: {why}")
            elif r["status"] == "incomplete":
                incomplete.append(f"{r['id']} has no evidence: {r['text']} ({why})")
            elif r["status"] == "manual":
                manual_reqs.append(r)

    core_ok = not problems and not incomplete

    # 4. Match the agent's own claims to the evidence (a canary receipt can back deploy claims).
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        commit = ""
    from . import canary as canary_mod
    canary = canary_mod.for_commit(root, commit)
    judged = claims_mod.judge(claims_mod.extract(claim_text), results, changes, core_ok, canary=canary)
    false_claims = [c for c in judged if c["status"] == "false"]
    unproven = [c for c in judged if c["status"] == "no_evidence"]
    for c in false_claims:
        fixes.append(f"Your claim is false: \"{c['text']}\" ({c['evidence']})")

    # 5. Outcome. Missing evidence never counts as success.
    if tampered:
        outcome = integrity.TAMPERED
    elif mutated_files:
        outcome = integrity.INCOMPLETE
    elif problems or false_claims:
        outcome = integrity.FAILED
    elif incomplete:
        outcome = integrity.INCOMPLETE
    elif (unproven or manual_reqs) and strict:
        outcome = integrity.UNVERIFIED
    else:
        outcome = integrity.VERIFIED
    verdict = {integrity.TAMPERED: "TAMPERED", integrity.FAILED: "NOT_DONE", integrity.INCOMPLETE: "NOT_DONE",
               integrity.UNVERIFIED: "UNPROVEN"}.get(outcome) or (
        "DONE_WITH_UNPROVEN_CLAIMS" if unproven or manual_reqs else "DONE")

    receipt = {
        "receipts_version": 2,
        "task": contract.get("task"),
        "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "outcome": outcome,
        "verdict": verdict,
        "exit": integrity.EXIT[outcome],
        "strict": bool(strict),
        "assurance": assurance,
        "contract_sha256": c_hash,
        "contract_source": source,
        "commit": commit,
        "tree_sha256": integrity.tree_hash(after),
        "changes": changes,
        "checks": results,
        "claims": judged,
        "requirements": requirements,
        "smart": smart_info if smart_on else None,
        "test_findings": test_findings,
        "test_config": settings.report(),
        "source_findings": source_findings,
        "mutation": mutation,
        "evidence": ("partly reused" if smart_info["reused"] else "fresh"),
        "problems": problems,
        "incomplete": incomplete,
        "fixes_for_agent": fixes,
    }
    counter = [0]
    for key in ("checks", "claims", "requirements", "test_findings", "source_findings", "problems", "incomplete", "fixes_for_agent", "task"):
        receipt[key] = integrity.redact_obj(receipt[key], counter)
    receipt["redactions"] = counter[0]
    body = json.dumps(receipt, sort_keys=True).encode()
    receipt["id"] = hashlib.sha256(body).hexdigest()[:8]
    if sign:
        signing.sign(receipt)

    hist = os.path.join(root, RECEIPTS_DIR, "history")
    integrity.atomic_write_json(os.path.join(hist, f"{time.strftime('%Y%m%d-%H%M%S')}-{receipt['id']}.json"), receipt)
    integrity.atomic_write_json(os.path.join(root, RECEIPTS_DIR, "latest.json"), receipt)
    if outcome == integrity.VERIFIED and not base and sign:
        # Remember this proven state, so the work can be resumed or rolled back to it later.
        try:
            from . import checkpoint
            checkpoint.create(root, note=f"receipt #{receipt['id']}", kind="verified")
        except Exception:  # a checkpoint must never break verification
            pass
    return receipt


def is_stale(root, receipt):
    """True if the candidate files changed after this receipt was written (None if unknown)."""
    if not receipt.get("tree_sha256"):
        return None
    return integrity.tree_hash(snapshot(root)) != receipt["tree_sha256"]


ICON = {"proven": "✅", "false": "❌", "no_evidence": "⚠️"}
OUTCOME_LINE = {
    "VERIFIED": "✅ VERIFIED: every check passed and the scope rules held",
    "FAILED": "❌ FAILED: send this back to the agent",
    "UNVERIFIED": "⚠️ UNVERIFIED: checks pass, but some claims or requirements have no machine evidence (strict mode)",
    "INCOMPLETE": "⚠️ INCOMPLETE: some evidence is missing or untrustworthy, so this can't be called done",
    "TAMPERED": "🚫 TAMPERED: the locked contract or baseline was changed",
    "BLOCKED": "⛔ BLOCKED",
}
VERDICT_LINE = {
    "DONE": "✅ DONE: every claim is backed by evidence",
    "DONE_WITH_UNPROVEN_CLAIMS": "✅ DONE (checks pass), but some claims have no evidence",
    "UNPROVEN": "⚠️ UNPROVEN: checks pass, but some claims have no evidence (strict mode)",
    "NOT_DONE": "❌ NOT DONE: send this back to the agent",
    "TAMPERED": "🚫 TAMPERED: the locked contract or baseline was changed",
    "NO_CONTRACT": "⚠️ NO CONTRACT",
}


def render(r):
    if r.get("outcome") == "BLOCKED" or r["verdict"] in ("NO_CONTRACT", "BLOCKED"):
        return f"⛔ BLOCKED ({r['verdict']})\n" + "\n".join(r["problems"])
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
        how = f"({c['seconds']}s)"
        if c.get("reused"):
            how = f"♻️ reused: identical inputs passed at {c['reused']['from']} ({c['reused']['original_seconds']}s saved)"
        elif c.get("mode") == "affected-only":
            how = f"({c['seconds']}s) ⚡ failed on the {len(c['selected'])} affected test file(s); full suite skipped"
        icon = "✅" if c["passed"] else "❌" if c.get("ran", True) else "⚠️"
        lines.append(f"  {icon} {c['name']}: `{c['run']}` → exit {c['exit_code']} {how}")
    tc = r.get("test_config")
    if tc:
        lines += ["", "Test settings changed in this task: " + ", ".join(i["file"] for i in tc["changed"][:8])]
        if tc["status"] == "allowed":
            lines.append("  approved in the contract (test_config: allow)")
        lines += [f"  ✅ {n}" for n in tc["notes"]] + [f"  ⚠️ {d['check']}: {d['reason']}" for d in tc["dependent"]]
    if r.get("requirements"):
        from . import dod
        met = sum(1 for q in r["requirements"] if q["status"] == "met")
        lines += ["", f"Definition of done ({met}/{len(r['requirements'])} met):"] + dod.render_requirements(r["requirements"])
    if r.get("test_findings"):
        lines += ["", "Test quality (tests added or changed in this task):"]
        for f in r["test_findings"][:12]:
            lines.append(f"  {'❌' if f['severity'] == 'strong' else '⚠️'} {f['file']}: {f['detail']}")
    if r.get("source_findings"):
        lines += ["", "Code written for the tests?"]
        for f in r["source_findings"][:8]:
            lines.append(f"  {'❌' if f['severity'] == 'strong' else '⚠️'} {f['file']}:{f['line']} {f['detail']}")
    m = r.get("mutation")
    if m:
        if m.get("ran"):
            lines += ["", f"Mutation sample: {m['caught']}/{m['tried']} small bugs planted in the changed lines were caught"]
            lines += [f"  survived: {s['file']}:{s['line']} ({s['change']})" for s in m["survived"][:8]]
        else:
            lines += ["", f"Mutation sample skipped: {m['why']}"]
    if r["claims"]:
        lines += ["", "Agent's claims:"]
        for c in r["claims"]:
            lines.append(f"  {ICON[c['status']]} \"{c['text']}\"")
            lines.append(f"      {c['evidence']}")
    if r["problems"]:
        lines += ["", "Problems:"] + [f"  • {p}" for p in r["problems"]]
    if r.get("incomplete"):
        lines += ["", "Missing or untrustworthy evidence:"] + [f"  • {p}" for p in r["incomplete"]]
    if r.get("outcome"):
        lines += ["", f"Outcome: {OUTCOME_LINE[r['outcome']]}",
                  f"Assurance: {r.get('assurance', 'local')} · legacy verdict: {r['verdict']}"]
    else:
        lines += ["", f"Verdict: {VERDICT_LINE[r['verdict']]}"]
    if r.get("redactions"):
        lines.append(f"Redacted {r['redactions']} likely secret(s) from this receipt.")
    if r.get("signature"):
        lines.append(f"Signed: {r['signature']['alg']} · check with `receipts check .receipts/latest.json`")
    if r["fixes_for_agent"] and r["exit"] != 0:
        lines += ["", "Feedback for the agent:"] + [f"  {i+1}. {f}" for i, f in enumerate(r["fixes_for_agent"])]
    return "\n".join(lines)
