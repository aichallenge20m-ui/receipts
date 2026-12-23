"""Smart Verify benchmark (v0.8): wall time and outcomes, with and without --smart.

A synthetic project with N modules, each with its own test file whose tests take a fixed time
(simulating a real suite). Each episode replays a typical agent loop:

  1. the agent's first attempt breaks the module it touches      -> verify (should FAIL)
  2. a second wrong attempt                                       -> verify (should FAIL)
  3. the correct fix                                              -> verify (should be VERIFIED)
  4. verify again with nothing changed (hook retry, human re-run) -> VERIFIED
  5. a README edit after the fix                                  -> VERIFIED
  6. a change that breaks a *different* module through an import -> FAIL

Every step runs twice from the same state, once plain and once with --smart, and the outcomes
must be identical. Run:  python3 bench/smart_bench.py [--modules 12] [--test-seconds 0.4] [--episodes 3]
Results: bench/smart_results.json
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from receipts import verify as vmod  # noqa: E402

PY = sys.executable


def sh(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, shell=True, check=True, capture_output=True)


def make_project(path, n, secs):
    os.makedirs(os.path.join(path, "tests"))
    for i in range(n):
        dep = f"from mod{i-1} import f{i-1}\n" if i % 4 else ""
        body = f"f{i-1}(1) - {i} + " if i % 4 else ""  # adds 0 while the dependency is correct
        with open(os.path.join(path, f"mod{i}.py"), "w") as fh:
            fh.write(f"{dep}def f{i}(x):\n    return {body}x + {i}\n")
        with open(os.path.join(path, "tests", f"test_mod{i}.py"), "w") as fh:
            fh.write(f"import time\nfrom mod{i} import f{i}\n\n"
                     f"def test_f{i}():\n    time.sleep({secs})\n    assert f{i}(1) == {1 + i}\n")
    with open(os.path.join(path, "README.md"), "w") as fh:
        fh.write("# demo\n")
    sh("git init -q && git add -A && git -c user.email=a@b -c user.name=a commit -qm init", path)


def write(path, rel, text):
    with open(os.path.join(path, rel), "w") as fh:
        fh.write(text)


def episode(path, target, other, n):
    good = open(os.path.join(path, f"mod{target}.py")).read()
    other_good = open(os.path.join(path, f"mod{other}.py")).read()
    return [
        ("first attempt breaks the module", lambda: write(path, f"mod{target}.py", good.replace("x +", "x * 0 +"))),
        ("second wrong attempt", lambda: write(path, f"mod{target}.py", good.replace("x +", "x - 1 +"))),
        ("correct fix", lambda: write(path, f"mod{target}.py", good + "\n# fixed\n")),
        ("verify again, nothing changed", lambda: None),
        ("README edit after the fix", lambda: write(path, "README.md", "# demo\n\nUpdated.\n")),
        ("change breaks another module via import", lambda: write(path, f"mod{other}.py", other_good.replace("x +", "x * 2 +"))),
    ]


def run_mode(proj_template, n, target, other, smart):
    work = tempfile.mkdtemp()
    proj = os.path.join(work, "p")
    shutil.copytree(proj_template, proj)
    home = os.path.join(work, "home")
    env_before = dict(os.environ)
    os.environ.update(RECEIPTS_HOME=home, RECEIPTS_SIGNING="hmac")
    try:
        sh(f'{PY} -m receipts init -t "fix mod{target}" -c "tests={PY} -m pytest -q" --no-detect', proj)
        rows = []
        for name, act in episode(proj, target, other, n):
            act()
            t = time.time()
            r = vmod.verify(proj, sign=False, smart=smart)
            rows.append({"step": name, "outcome": r["outcome"], "seconds": round(time.time() - t, 2),
                         "reused": bool(r.get("smart") and r["smart"]["reused"]),
                         "fail_fast": bool(r.get("smart") and r["smart"]["fail_fast"])})
        return rows
    finally:
        os.environ.clear()
        os.environ.update(env_before)
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modules", type=int, default=12)
    ap.add_argument("--test-seconds", type=float, default=0.4)
    ap.add_argument("--episodes", type=int, default=3)
    a = ap.parse_args()
    env = dict(os.environ, PYTHONPATH=os.path.dirname(HERE))
    os.environ.update(env)
    tmpl = tempfile.mkdtemp()
    proj = os.path.join(tmpl, "p")
    make_project(proj, a.modules, a.test_seconds)
    # targets spread across the project; `other` is a module that imports the target's chain
    pairs = [(1, 3), (5, 7), (9, 11), (2, 6), (6, 10)][: a.episodes]
    episodes, mismatches = [], 0
    for target, other in pairs:
        plain = run_mode(proj, a.modules, target, other, smart=False)
        smart = run_mode(proj, a.modules, target, other, smart=True)
        for p, s in zip(plain, smart):
            if p["outcome"] != s["outcome"]:
                mismatches += 1
        episodes.append({"target": target, "other": other, "plain": plain, "smart": smart})
        print(f"episode mod{target}: plain {sum(r['seconds'] for r in plain):.1f}s · smart {sum(r['seconds'] for r in smart):.1f}s")
    steps = [r["step"] for r in episodes[0]["plain"]]
    per_step = []
    for i, step in enumerate(steps):
        p = sum(e["plain"][i]["seconds"] for e in episodes)
        s = sum(e["smart"][i]["seconds"] for e in episodes)
        per_step.append({"step": step, "plain_seconds": round(p, 2), "smart_seconds": round(s, 2),
                         "saved_pct": round(100 * (p - s) / p, 1) if p else 0.0,
                         "outcome": episodes[0]["plain"][i]["outcome"]})
    tp = sum(x["plain_seconds"] for x in per_step)
    ts = sum(x["smart_seconds"] for x in per_step)
    out = {"benchmark": "smart-verify-v0.8", "modules": a.modules, "test_seconds_each": a.test_seconds,
           "episodes": len(episodes), "outcome_mismatches": mismatches,
           "total_plain_seconds": round(tp, 2), "total_smart_seconds": round(ts, 2),
           "saved_pct": round(100 * (tp - ts) / tp, 1), "per_step": per_step, "episodes_detail": episodes}
    with open(os.path.join(HERE, "smart_results.json"), "w") as fh:
        json.dump(out, fh, indent=2)
    print(f"\n{'step':<42}{'plain':>8}{'smart':>8}{'saved':>8}  outcome")
    for x in per_step:
        print(f"{x['step']:<42}{x['plain_seconds']:>7.1f}s{x['smart_seconds']:>7.1f}s{x['saved_pct']:>7.1f}%  {x['outcome']}")
    print(f"{'TOTAL':<42}{tp:>7.1f}s{ts:>7.1f}s{out['saved_pct']:>7.1f}%")
    print(f"Outcome mismatches between plain and smart: {mismatches}")
    shutil.rmtree(tmpl, ignore_errors=True)


if __name__ == "__main__":
    main()
