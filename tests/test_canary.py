"""Canary Receipts against a fake service we can make healthy, broken or quiet."""

import json
import os
import subprocess
import sys

import pytest

from test_scenarios import BUGGY, FIXED, TEST, sh  # noqa: F401
from test_week2 import cli

PY = sys.executable
SVC = '''import json, sys
s = json.load(open("svc.json"))
print({"version": s["version"], "traffic": s["traffic"], "errors": s["error_rate"]}[sys.argv[1]])
'''


def canary_cfg(window=0.01, min_requests=100, max_err=1.0):
    return {"min_requests": min_requests, "window_minutes": window, "interval_seconds": 0.3,
            "traffic": {"run": f"{PY} svc.py traffic"},
            "checks": [{"name": "serving new version", "run": f"{PY} svc.py version", "expect": "{version}"},
                       {"name": "error rate %", "run": f"{PY} svc.py errors", "max": max_err}]}


@pytest.fixture
def svc(tmp_path):
    proj = tmp_path / "svc"
    proj.mkdir()
    env = {**os.environ, "RECEIPTS_HOME": str(tmp_path / "home")}
    (proj / "svc.py").write_text(SVC)
    (proj / "calc.py").write_text(FIXED)
    (proj / "test_calc.py").write_text(TEST)
    (proj / "receipts.contract.json").write_text(json.dumps({"version": 1, "checks": [], "canary": canary_cfg()}))
    g = "git -c user.email=a@b -c user.name=t"
    sh(f"git init -q -b main && git add -A && {g} commit -qm base", proj, check=True)
    sha = sh("git rev-parse HEAD", proj).stdout.strip()

    def state(**kw):
        cur = {"version": sha, "traffic": 0, "error_rate": 0.0}
        p = proj / "svc.json"
        if p.exists():
            cur.update(json.loads(p.read_text()))
        cur.update(kw)
        p.write_text(json.dumps(cur))
    return proj, env, sha, state


def canary(proj, env, sha, *extra):
    r = cli(f"canary --version {sha} --json {' '.join(extra)}", proj, env)
    return r.returncode, json.loads(r.stdout)


def test_low_traffic_is_deployed_not_verified(svc):
    proj, env, sha, state = svc
    state(traffic=10)
    code, r = canary(proj, env, sha)
    assert code == 3 and r["state"] == "DEPLOYED_NOT_VERIFIED"
    assert "below the 100 requests" in r["reason"]


def test_never_verified_on_low_traffic_even_with_bad_metrics_pending(svc):
    proj, env, sha, state = svc
    state(traffic=5, error_rate=50.0)  # too little data to judge either way
    code, r = canary(proj, env, sha)
    assert r["state"] == "DEPLOYED_NOT_VERIFIED"


def test_high_error_rate_fails(svc):
    proj, env, sha, state = svc
    state(traffic=1000, error_rate=4.2)
    code, r = canary(proj, env, sha)
    assert code == 1 and r["state"] == "FAILED" and "over the limit of 1" in r["reason"]


def test_old_version_still_serving_fails(svc):
    proj, env, sha, state = svc
    state(traffic=1000, version="0000000old")
    code, r = canary(proj, env, sha)
    assert code == 1 and "serving new version" in r["reason"]


def test_watch_until_verified(svc):
    proj, env, sha, state = svc
    state(traffic=1000, error_rate=0.2)
    code, r = canary(proj, env, sha, "--watch")
    assert code == 0 and r["state"] == "VERIFIED" and r["samples"] >= 2


def test_repeated_runs_build_up_the_window(svc):
    proj, env, sha, state = svc
    state(traffic=1000, error_rate=0.2)
    code, r = canary(proj, env, sha)
    assert r["state"] == "DEPLOYED_NOT_VERIFIED" and "Waiting for the full window" in r["reason"]
    import time
    time.sleep(0.8)
    code, r = canary(proj, env, sha)
    assert code == 0 and r["state"] == "VERIFIED"


def test_a_failure_inside_the_window_sticks(svc):
    proj, env, sha, state = svc
    state(traffic=1000, error_rate=3.0)
    canary(proj, env, sha)
    state(error_rate=0.1)  # recovering later doesn't erase the bad sample
    code, r = canary(proj, env, sha)
    assert r["state"] == "FAILED"


def test_canary_receipt_is_signed_and_tamper_evident(svc):
    proj, env, sha, state = svc
    state(traffic=1000, error_rate=3.0)
    canary(proj, env, sha)
    p = proj / ".receipts" / "canary" / "latest.json"
    assert cli("check .receipts/canary/latest.json", proj, env).returncode == 0
    r = json.loads(p.read_text())
    r["state"] = "VERIFIED"
    p.write_text(json.dumps(r))
    assert cli("check .receipts/canary/latest.json", proj, env).returncode == 1


def test_limits_come_from_base_branch(svc):
    proj, env, sha, state = svc
    g = "git -c user.email=a@b -c user.name=t"
    sh("git checkout -qb deploy", proj, check=True)
    c = json.loads((proj / "receipts.contract.json").read_text())
    c["canary"]["checks"][1]["max"] = 99.0  # a deploy trying to loosen its own error limit
    (proj / "receipts.contract.json").write_text(json.dumps(c))
    sh(f"git add -A && {g} commit -qm loosen", proj, check=True)
    state(traffic=1000, error_rate=5.0)
    code, r = canary(proj, env, sha, "--config-ref main")
    assert code == 1 and r["config_source"] == "main:receipts.contract.json"


def test_chain_ci_receipt_and_deploy_claim(svc):
    proj, env, sha, state = svc
    assert cli("init -t ship -a calc.py --no-change-required", proj, env).returncode == 0
    # CI receipt first
    r = json.loads(cli('verify --json --claim "All tests pass. Deployed to staging."', proj, env).stdout)
    assert r["commit"] == sha
    deploy = [c for c in r["claims"] if c["kind"] == "deploy"][0]
    assert deploy["status"] == "no_evidence"
    # canary verifies the deploy
    state(traffic=1000, error_rate=0.1)
    code, cr = canary(proj, env, sha, "--watch")
    assert code == 0 and cr["ci_receipt"]["id"] == r["id"]
    r = json.loads(cli('verify --json --claim "All tests pass. Deployed to staging."', proj, env).stdout)
    deploy = [c for c in r["claims"] if c["kind"] == "deploy"][0]
    assert deploy["status"] == "proven" and "Canary receipt" in deploy["evidence"]


def test_tolerance_ignores_a_single_blip_but_fails_sustained_errors(svc):
    proj, env, sha, state = svc
    c = json.loads((proj / "receipts.contract.json").read_text())
    c["canary"]["fail_after_consecutive"] = 2
    (proj / "receipts.contract.json").write_text(json.dumps(c))
    state(traffic=1000, error_rate=3.0)
    code, r = canary(proj, env, sha)           # one bad sample: not failed yet
    assert r["state"] == "DEPLOYED_NOT_VERIFIED"
    state(error_rate=0.1)
    code, r = canary(proj, env, sha)           # recovered: the blip is forgiven
    assert r["state"] != "FAILED"
    state(error_rate=3.0)
    canary(proj, env, sha)
    code, r = canary(proj, env, sha)           # two bad in a row: failed
    assert code == 1 and r["state"] == "FAILED"
