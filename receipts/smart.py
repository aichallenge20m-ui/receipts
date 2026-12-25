"""Smart Verify (v0.8): spend less time re-running checks, without ever claiming more.

Two mechanisms, both opt-in (`receipts verify --smart`, or `"smart": true` in the contract):

1. Evidence reuse. A check that passed is stored with a key made of everything that can change
   its result: the check definition, the hash of its input files (all candidate files unless the
   check lists `inputs` globs), the hidden-test folder, the toolchain (interpreter, platform, the
   resolved command binary) and selected environment variables. If a later verification has the
   identical key, the earlier pass is reused and the receipt says so. Any difference re-runs the
   check. Only clean passes are stored; failures are always re-run. The store lives outside the
   repo and every entry carries an HMAC made with this machine's key, so an entry the agent
   writes or edits is ignored.

2. Fail fast. For pytest checks, the tests that import a changed Python module (directly or
   through other modules) run first. If they fail, the check fails without running the whole
   suite. If they pass, the full suite still runs (or is reused) before anything is VERIFIED.
   When the impact can't be worked out (a non-Python file changed, conftest changed, a file
   can't be parsed), nothing is skipped.

Neither mechanism can turn a failure into a pass: reuse only replays a pass for identical
inputs, and fail-fast only ever ends a check early with a failure.
"""

import ast
import hashlib
import hmac
import json
import os
import platform
import shlex
import shutil
import sys
import time

from .state import matches

CACHE_VERSION = 1
DEFAULT_ENV_KEYS = ("PYTHONPATH", "NODE_ENV", "CI", "VIRTUAL_ENV", "GOFLAGS", "RUSTFLAGS")


# --------------------------------------------------------------------------- the store

def _home():
    return os.environ.get("RECEIPTS_HOME", os.path.join(os.path.expanduser("~"), ".receipts"))


def cache_dir(root):
    repo_id = hashlib.sha256(os.path.abspath(root).encode()).hexdigest()[:16]
    return os.path.join(_home(), "cache", repo_id)


def _mac(body):
    from .signing import _hmac_key
    return hmac.new(_hmac_key(), json.dumps(body, sort_keys=True, separators=(",", ":")).encode(),
                    hashlib.sha256).hexdigest()


def clear(root):
    d = cache_dir(root)
    n = len(os.listdir(d)) if os.path.isdir(d) else 0
    shutil.rmtree(d, ignore_errors=True)
    return n


# --------------------------------------------------------------------------- keys

def _toolchain(cmd):
    first = ""
    try:
        first = shlex.split(cmd)[0]
    except (ValueError, IndexError):
        pass
    exe = shutil.which(first) if first else None
    stamp = None
    if exe:
        try:
            st = os.stat(os.path.realpath(exe))
            stamp = [os.path.realpath(exe), st.st_size, int(st.st_mtime)]
        except OSError:
            stamp = [exe]
    return {"python": sys.version, "platform": platform.platform(), "command_binary": stamp}


def _holdout_hash(root):
    from . import contract as ct
    d = ct.holdout_dir(root)
    if not os.path.isdir(d):
        return None
    h = hashlib.sha256()
    for dirpath, dirnames, files in sorted(os.walk(d)):
        dirnames.sort()
        for f in sorted(files):
            p = os.path.join(dirpath, f)
            h.update(os.path.relpath(p, d).encode() + b"\0")
            with open(p, "rb") as fh:
                h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


def check_key(root, check, snap, default_timeout):
    """Everything that can change this check's result, hashed."""
    inputs = check.get("inputs")
    files = {p: d for p, d in snap.items() if not inputs or matches(p, inputs)}
    env_keys = check.get("env", DEFAULT_ENV_KEYS)
    body = {
        "v": CACHE_VERSION,
        "check": {k: check.get(k) for k in ("name", "run", "expect_exit", "inputs", "env")},
        "timeout": check.get("timeout", default_timeout),
        "files": hashlib.sha256("".join(f"{p}\0{d}\n" for p, d in sorted(files.items())).encode()).hexdigest(),
        "holdout": _holdout_hash(root) if "{holdout}" in check["run"] else None,
        "toolchain": _toolchain(check["run"]),
        "env": {k: os.environ.get(k) for k in env_keys},
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(), len(files)


def lookup(root, key):
    """Return a stored pass for this key, or (None, reason)."""
    path = os.path.join(cache_dir(root), key + ".json")
    try:
        with open(path, encoding="utf-8") as fh:
            entry = json.load(fh)
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        return None, "unreadable evidence entry ignored"
    body = {k: v for k, v in entry.items() if k != "mac"}
    if not hmac.compare_digest(entry.get("mac", ""), _mac(body)) or body.get("key") != key:
        return None, "evidence entry failed its integrity check and was ignored"
    if not body.get("result", {}).get("passed"):
        return None, "stored entry is not a pass"
    return body, None


def store(root, key, result, receipt_hint=""):
    if not (result.get("passed") and result.get("ran")):
        return False
    body = {"key": key, "stored_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "receipt": receipt_hint,
            "result": {k: result[k] for k in ("name", "run", "exit_code", "passed", "seconds", "ran", "output_tail")}}
    body_mac = dict(body, mac=_mac(body))
    from .integrity import atomic_write_json
    atomic_write_json(os.path.join(cache_dir(root), key + ".json"), body_mac)
    return True


def replay(entry):
    r = dict(entry["result"])
    r["reused"] = {"from": entry["stored_at"], "original_seconds": r["seconds"]}
    r["seconds"] = 0.0
    return r


# --------------------------------------------------------------------------- impact analysis (Python)

def _module_name(rel):
    if not rel.endswith(".py"):
        return None
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if parts and parts[0] == "src":
        parts = parts[1:]
    return ".".join(parts) if parts else None


def _imports(root, rel):
    """Module names a file imports, or None if it can't be parsed."""
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=rel)
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
        return None
    pkg = _module_name(rel) or ""
    pkg_parts = pkg.split(".")[:-1] if not rel.endswith("__init__.py") else pkg.split(".")
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg_parts[:len(pkg_parts) - node.level + 1] if node.level > 1 else pkg_parts
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            if mod:
                out.add(mod)
                out.update(f"{mod}.{a.name}" for a in node.names)
    return out


def _is_test(rel):
    base = rel.rsplit("/", 1)[-1]
    return base.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py"))


def affected_tests(root, files, changed):
    """Test files that import (transitively) a changed module. Returns (tests, reason):
    tests is None when impact can't be determined safely (then nothing may be skipped)."""
    if not changed:
        return None, "nothing changed"
    for rel in changed:
        if rel not in files:
            return None, f"{rel} was deleted"
        if not rel.endswith(".py"):
            return None, f"{rel} is not a Python file"
        if rel.rsplit("/", 1)[-1] == "conftest.py":
            return None, "conftest.py changed"
    py = [f for f in files if f.endswith(".py")]
    mods = {}
    for rel in py:
        m = _module_name(rel)
        if m:
            mods[m] = rel
    graph = {}
    for rel in py:
        imps = _imports(root, rel)
        if imps is None:
            return None, f"{rel} could not be parsed"
        deps = set()
        for name in imps:
            parts = name.split(".")
            for i in range(len(parts), 0, -1):
                cand = ".".join(parts[:i])
                if cand in mods:
                    deps.add(mods[cand])
                    break
                # flat layouts: tests often do `from calc import add` for src/calc.py etc.
                tail = [m for m in mods if m.endswith("." + cand)]
                if len(tail) == 1:
                    deps.add(mods[tail[0]])
                    break
        graph[rel] = deps
    hit = set(changed)
    # reverse closure: anything that depends on something hit
    grew = True
    while grew:
        grew = False
        for rel, deps in graph.items():
            if rel not in hit and deps & hit:
                hit.add(rel)
                grew = True
    tests = sorted(r for r in hit if _is_test(r) and r in files)
    all_tests = [r for r in files if _is_test(r)]
    if all_tests and len(tests) * 2 > len(all_tests):
        # Running "the affected tests first" would be most of the suite, and the full suite still has to
        # run after it, so fail-fast would nearly double a passing run. Go straight to the full suite.
        return None, f"the change affects {len(tests)} of {len(all_tests)} test files"
    return tests, None


def can_fail_fast(cmd):
    """Only plain pytest commands (flags, no paths or option values), so adding test files
    can't run tests the check itself wouldn't run."""
    if "{holdout}" in cmd:
        return False
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return False
    if any(t in ("&&", "||", ";", "|") or any(ch in t for ch in ";|&<>`$") for t in toks):
        return False
    idx = next((i for i, t in enumerate(toks) if t == "pytest" or t.endswith("/pytest")), None)
    if idx is None:
        return False
    if idx >= 2 and toks[idx - 1] == "-m" and "python" in toks[idx - 2].rsplit("/", 1)[-1]:
        pass
    elif idx != 0:
        return False
    # Options whose value can't change which tests run; they take the next token as their value.
    harmless_with_value = {"-p", "-c", "-o", "-W", "-n", "--rootdir", "--tb", "--durations", "--maxfail",
                           "--basetemp", "--import-mode", "--color", "--cov", "--cov-report"}
    # Filters and selections: adding test files could run tests the check itself wouldn't.
    excluded = {"-k", "-m", "--deselect", "--ignore", "--ignore-glob", "--lf", "--last-failed", "--sw", "--stepwise"}
    rest = toks[idx + 1:]
    i = 0
    while i < len(rest):
        t = rest[i]
        name = t.split("=", 1)[0]
        if not t.startswith("-") or name in excluded:
            return False  # a path, a test id, or a filter
        if t in harmless_with_value:
            i += 2
            continue
        i += 1
    return True


def subset_command(cmd, tests):
    from .runners import quote
    return f"{cmd} -x " + " ".join(quote(t) for t in tests)
