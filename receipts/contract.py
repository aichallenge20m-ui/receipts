"""The definition of done: drafted, approved by a human, then locked by hash."""

import hashlib
import json
import os
import time

from .state import RECEIPTS_DIR

CONTRACT_FILE = "contract.json"
BASELINE_FILE = "baseline.json"

DEFAULT_PROTECTED = [
    "test_*.py", "*_test.py", "tests/**", "test/**", "__tests__/**",
    "*.test.js", "*.test.ts", "*.spec.js", "*.spec.ts", "*_test.go",
    "conftest.py", "pytest.ini", "jest.config.*", ".github/workflows/**",
]


def detect_checks(root):
    """Guess the project's test/build commands so the human only has to approve."""
    checks = []
    has = lambda name: os.path.exists(os.path.join(root, name))

    if has("package.json"):
        try:
            with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
                scripts = json.load(fh).get("scripts", {})
        except (OSError, ValueError):
            scripts = {}
        if "test" in scripts:
            checks.append({"name": "tests", "run": "npm test --silent"})
        if "build" in scripts:
            checks.append({"name": "build", "run": "npm run build --silent"})
        if "lint" in scripts:
            checks.append({"name": "lint", "run": "npm run lint --silent"})
    if has("pyproject.toml") or has("setup.py") or has("pytest.ini") or has("tests") or any(
        f.startswith("test_") and f.endswith(".py") for f in os.listdir(root)
    ):
        if not any(c["name"] == "tests" for c in checks):
            checks.append({"name": "tests", "run": "python3 -m pytest -q"})
    if has("Cargo.toml"):
        checks.append({"name": "tests", "run": "cargo test --quiet"})
    if has("go.mod"):
        checks.append({"name": "tests", "run": "go test ./..."})
    if has("Makefile") and not checks:
        checks.append({"name": "tests", "run": "make test"})
    return checks


def draft(task, checks, allowed=None, protected=None, require_change=True, requirements=None):
    c = {
        "version": 1,
        "task": task,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "checks": checks,
        "scope": {
            "allowed": allowed or ["**"],
            "protected": protected if protected is not None else DEFAULT_PROTECTED,
        },
        "require_change": require_change,
    }
    if requirements:
        c["requirements"] = requirements
    return c


def canonical_hash(contract):
    blob = json.dumps(contract, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def paths(root):
    d = os.path.join(root, RECEIPTS_DIR)
    return d, os.path.join(d, CONTRACT_FILE), os.path.join(d, BASELINE_FILE)


def _lock_path(root):
    """The lock lives outside the repo, so editing the repo can't forge it."""
    home = os.environ.get("RECEIPTS_HOME", os.path.join(os.path.expanduser("~"), ".receipts"))
    repo_id = hashlib.sha256(os.path.abspath(root).encode()).hexdigest()[:16]
    return os.path.join(home, "locks", repo_id + ".json")


def holdout_dir(root):
    """Hidden tests live outside the repo, where the agent can't read or edit them."""
    return _lock_path(root)[:-5] + "-holdout"


def store_holdout(root, src):
    import shutil
    dest = holdout_dir(root)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    return dest


def write_lock(root, contract_hash, baseline_hash, contract=None):
    """Record the approved hashes outside the repo. A copy of the approved contract is kept too,
    so a later re-approval can show exactly what got weaker."""
    path = _lock_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {"repo": os.path.abspath(root), "contract_sha256": contract_hash,
            "baseline_sha256": baseline_hash, "locked": time.time()}
    if contract is not None:
        data["contract"] = contract
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def read_lock(root):
    try:
        with open(_lock_path(root), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def file_hash(path):
    return canonical_hash(load_json(path))
