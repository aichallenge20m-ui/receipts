"""Test-runner adapters (v0.13): fail-fast and the fails-on-original-code proof beyond Python.

Each adapter knows, for one test runner:
  * whether a contract command is a plain invocation of it (no paths or filters, so adding test
    targets can't run tests the check itself wouldn't);
  * which test targets a change affects (fail-fast), or that it can't tell, in which case nothing
    is skipped;
  * how to run only the new tests against the original code, and how to read that run:
    'ok' = they fail there (they reproduce the bug), 'fail' = they pass there, 'missing' = they
    can't even build or load there, which shows they need new code rather than reproduce a bug.

Supported: pytest (Python), go test (Go), node --test (JavaScript), Jest, Vitest, cargo test (Rust:
proof only; fail-fast isn't offered because Rust compiles a whole crate anyway).
"""

import json
import os
import re
import shlex

from .state import matches

_SHELL = re.compile(r"[;|&<>`$]")
_CMD_SPECIAL = set(' \t&|<>^()%!"\'')


def quote(arg, windows=None):
    """Quote one argument for the shell that runs checks: /bin/sh on Unix, cmd.exe on Windows,
    which doesn't understand single quotes and treats | ^ & < > ( ) as operators outside double quotes."""
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return shlex.quote(arg)
    if arg and not (set(arg) & _CMD_SPECIAL):
        return arg
    return '"' + arg.replace('"', '\\"') + '"'


def _tokens(cmd):
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return None
    if any(_SHELL.search(t) for t in toks):
        return None
    return toks


def _majority(n_hit, n_all, what):
    if n_all and n_hit * 2 > n_all:
        return f"the change affects {n_hit} of {n_all} {what}"
    return None


# ----------------------------------------------------------------------------------- Python

class Pytest:
    name, language, fail_fast = "pytest", "python", True

    @staticmethod
    def matches(cmd, root):
        from .smart import can_fail_fast
        return can_fail_fast(cmd)

    @staticmethod
    def is_test(rel):
        from .smart import _is_test
        return _is_test(rel)

    @staticmethod
    def affected(root, files, changed):
        from .smart import affected_tests
        return affected_tests(root, files, changed)

    @staticmethod
    def subset_command(cmd, targets, changed=None):
        from .smart import subset_command
        return subset_command(cmd, targets)

    no_tests_exit = (5,)

    @staticmethod
    def proof_file(rel):  # as in 0.10-0.12: every new .py file matching the test globs (helpers included)
        return rel.endswith(".py")

    @staticmethod
    def baseline_command(cmd, new_tests, root):
        return cmd + " -p no:cacheprovider " + " ".join(quote(t) for t in new_tests)

    @staticmethod
    def classify(code, out, new_tests):
        names = ", ".join(new_tests)
        if code == 1:
            return "ok", f"the new tests ({names}) fail on the original code (exit 1)"
        if code == 0:
            return "fail", f"the new tests ({names}) already pass on the original code, so they don't reproduce the bug"
        if code == 5:
            return "missing", "no tests were collected from the new files"
        tail = out.strip().splitlines()[-1:] or [""]
        return "missing", (f"the new tests can't even load on the original code (exit {code}: {tail[0][:120]}); "
                           "that shows they need new code, not that they reproduce the bug")


class Unittest:
    """`python -m unittest` / `python -m unittest discover [-s DIR] [-t .] [-p PATTERN]`: proof only."""
    name, language, fail_fast = "unittest", "python", False
    no_tests_exit = (5,)
    _VALUED = ("-s", "--start-directory", "-p", "--pattern", "-t", "--top-level-directory", "-k")

    @classmethod
    def _parts(cls, cmd):
        t = _tokens(cmd)
        if not t or len(t) < 3 or t[1:3] != ["-m", "unittest"] or "python" not in os.path.basename(t[0]):
            return None
        rest = t[3:]
        if rest[:1] == ["discover"]:
            rest = rest[1:]
        flags, i = [], 0
        while i < len(rest):
            x = rest[i]
            if x in cls._VALUED:
                if x == "-k" or i + 1 >= len(rest):
                    return None  # a name filter
                if x in ("-t", "--top-level-directory") and rest[i + 1] not in (".", "./"):
                    return None  # another top level changes how test files import
                i += 2
                continue
            if x.startswith("-k") or not x.startswith("-"):
                return None  # a filter or a test path
            flags.append(x)
            i += 1
        return t[0], flags

    @classmethod
    def matches(cls, cmd, root):
        return cls._parts(cmd) is not None

    @staticmethod
    def is_test(rel):
        base = rel.rsplit("/", 1)[-1]
        return base.endswith(".py") and (base.startswith("test") or base.endswith("_test.py"))

    @staticmethod
    def affected(root, files, changed):
        return None, "unittest can't run only the related tests"

    @classmethod
    def baseline_command(cls, cmd, new_tests, root):
        py, flags = cls._parts(cmd)
        mods = [t[:-3].replace("/", ".") for t in new_tests]
        return " ".join([quote(py), "-m", "unittest"] + [quote(f) for f in flags] + mods)

    @staticmethod
    def classify(code, out, new_tests):
        names = ", ".join(new_tests)
        if re.search(r"Failed to import test module|ImportError|ModuleNotFoundError|AttributeError: module", out):
            return "missing", ("the new tests can't load against the original code (a missing module or name); "
                               "that shows they need new code, not that they reproduce the bug")
        if code == 5 or re.search(r"^Ran 0 tests", out, re.M):
            return "missing", "no tests ran from the new files"
        if code == 0:
            return "fail", f"the new tests ({names}) already pass on the original code, so they don't reproduce the bug"
        if re.search(r"^FAILED \(", out, re.M):
            return "ok", f"the new tests ({names}) fail on the original code"
        return "missing", f"the new tests didn't run cleanly on the original code (exit {code})"


# ----------------------------------------------------------------------------------- Go

_GO_IMPORT_BLOCK = re.compile(r"^import\s*\((.*?)\)", re.S | re.M)
_GO_IMPORT_LINE = re.compile(r'^import\s+(?:[\w.]+\s+)?"([^"]+)"', re.M)
_GO_QUOTED = re.compile(r'"([^"]+)"')
_GO_TESTFUNC = re.compile(r"^func\s+(Test\w+)\s*\(\s*\w+\s+\*testing\.T\s*\)", re.M)


def _go_module(root):
    try:
        with open(os.path.join(root, "go.mod"), encoding="utf-8") as fh:
            m = re.search(r"^module\s+(\S+)", fh.read(), re.M)
            return m.group(1) if m else None
    except OSError:
        return None


def _read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


class GoTest:
    name, language, fail_fast = "go test", "go", True
    no_tests_exit = ()

    @staticmethod
    def matches(cmd, root):
        t = _tokens(cmd)
        if not t or t[:2] != ["go", "test"]:
            return False
        rest = t[2:]
        if any(x in ("-run", "-skip") or x.startswith(("-run=", "-skip=")) for x in rest):
            return False  # a filter: adding packages could run tests the check wouldn't
        pkgs = [x for x in rest if not x.startswith("-")]
        return pkgs == ["./..."]

    @staticmethod
    def is_test(rel):
        return rel.endswith("_test.go")

    @staticmethod
    def _dir(rel):
        return rel.rsplit("/", 1)[0] if "/" in rel else ""

    @classmethod
    def affected(cls, root, files, changed):
        if not changed:
            return None, "nothing changed"
        mod = _go_module(root)
        if not mod:
            return None, "no go.mod"
        for rel in changed:
            if rel not in files:
                return None, f"{rel} was deleted"
            if not rel.endswith(".go"):
                return None, f"{rel} is not a Go file"
        go_files = [f for f in files if f.endswith(".go")]
        pkg_imports = {}
        for rel in go_files:
            text = _read(root, rel)
            if text is None:
                return None, f"{rel} could not be read"
            imps = set(_GO_IMPORT_LINE.findall(text))
            for block in _GO_IMPORT_BLOCK.findall(text):
                imps.update(_GO_QUOTED.findall(block))
            d = cls._dir(rel)
            for imp in imps:
                if imp == mod or imp.startswith(mod + "/"):
                    pkg_imports.setdefault(d, set()).add(imp[len(mod) + 1:] if imp != mod else "")
            pkg_imports.setdefault(d, set())
        hit = {cls._dir(c) for c in changed}
        grew = True
        while grew:
            grew = False
            for d, deps in pkg_imports.items():
                if d not in hit and deps & hit:
                    hit.add(d)
                    grew = True
        test_pkgs = sorted({cls._dir(f) for f in go_files if cls.is_test(f)})
        targets = [d for d in test_pkgs if d in hit]
        why = _majority(len(targets), len(test_pkgs), "test packages")
        return (None, why) if why else (targets, None)

    @staticmethod
    def _pkg(d):
        return "./" + d if d else "."

    @classmethod
    def subset_command(cls, cmd, targets, changed=None):
        t = _tokens(cmd)
        flags = [x for x in t[2:] if x.startswith("-")]
        return " ".join(["go", "test"] + [quote(f) for f in flags] + ["-failfast"]
                        + [cls._pkg(d) for d in targets])

    @classmethod
    def baseline_command(cls, cmd, new_tests, root):
        names = []
        for rel in new_tests:
            names += _GO_TESTFUNC.findall(_read(root, rel) or "")
        if not names:
            return None
        t = _tokens(cmd)
        flags = [x for x in t[2:] if x.startswith("-") and x not in ("-failfast",)]
        dirs = sorted({cls._dir(r) for r in new_tests})
        run = "^(" + "|".join(sorted(set(names))) + ")$"
        return " ".join(["go", "test"] + [quote(f) for f in flags] + ["-count=1", "-run", quote(run)]
                        + [cls._pkg(d) for d in dirs])

    @staticmethod
    def classify(code, out, new_tests):
        names = ", ".join(new_tests)
        if re.search(r"\[(build|setup) failed\]|^# \S+\n|undefined: ", out, re.M):
            return "missing", ("the new tests don't compile against the original code; that shows they need new "
                               "code, not that they reproduce the bug")
        if code == 0:
            if "no tests to run" in out:
                return "missing", "no test functions from the new files ran"
            return "fail", f"the new tests ({names}) already pass on the original code, so they don't reproduce the bug"
        if "--- FAIL" in out:
            return "ok", f"the new tests ({names}) fail on the original code"
        return "missing", f"the new tests didn't run cleanly on the original code (exit {code})"


# ----------------------------------------------------------------------------------- JavaScript

_JS_EXT = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")
_JS_SPEC = re.compile(r"""(?:\brequire\s*\(\s*|\bimport\s*\(\s*|\bfrom\s+|^\s*import\s+)['"](\.{1,2}/[^'"]+)['"]""", re.M)
_JS_MISSING = re.compile(r"ERR_MODULE_NOT_FOUND|Cannot find module|does not provide an export named|"
                         r"Failed to (?:load|resolve import)|Test suite failed to run|is not exported")


def _js_resolve(rel_dir, spec, files):
    base = os.path.normpath(os.path.join(rel_dir, spec)).replace(os.sep, "/")
    cands = [base] + [base + e for e in _JS_EXT] + [base + "/index" + e for e in _JS_EXT]
    if base.endswith(".js"):
        cands += [base[:-3] + e for e in (".ts", ".tsx", ".jsx")]
    return next((c for c in cands if c in files), None)


def _package_script(root, cmd):
    """`npm test` / `npm run test` / `npm run X` → the script it runs, or None."""
    t = _tokens(cmd)
    if not t or t[0] not in ("npm", "pnpm", "yarn"):
        return None
    if t[1:2] == ["test"] or t[1:2] == ["t"]:
        name, extra = "test", t[2:]
    elif t[1:2] == ["run"] and len(t) > 2:
        name, extra = t[2], t[3:]
    else:
        return None
    if any(not x.startswith("-") and x != "--" for x in extra):
        return None
    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
            return (json.load(fh).get("scripts") or {}).get(name)
    except (OSError, ValueError):
        return None


class _JS:
    language, fail_fast = "javascript", True
    no_tests_exit = ()

    @classmethod
    def _invocation(cls, cmd, root):
        """The runner command line (resolving `npm test` to its script), or None."""
        script = _package_script(root, cmd)
        return script if script is not None else cmd

    @staticmethod
    def changed_sources(changed):
        return [c for c in changed if c.endswith(_JS_EXT)]

    @staticmethod
    def classify(code, out, new_tests):
        names = ", ".join(new_tests)
        if _JS_MISSING.search(out):
            return "missing", ("the new tests can't load against the original code (a missing module or export); "
                               "that shows they need new code, not that they reproduce the bug")
        if code == 0:
            return "fail", f"the new tests ({names}) already pass on the original code, so they don't reproduce the bug"
        return "ok", f"the new tests ({names}) fail on the original code (exit {code})"


class NodeTest(_JS):
    name = "node --test"

    @classmethod
    def _flags(cls, cmd, root):
        inv = cls._invocation(cmd, root)
        t = _tokens(inv or "")
        if not t or t[0] != "node" or "--test" not in t:
            return None
        rest = [x for x in t[1:]]
        if any(not x.startswith("-") for x in rest) or any(x.startswith("--test-name-pattern") for x in rest):
            return None
        return rest

    @classmethod
    def matches(cls, cmd, root):
        return cls._flags(cmd, root) is not None

    @staticmethod
    def is_test(rel):
        base = rel.rsplit("/", 1)[-1]
        if not base.endswith((".js", ".mjs", ".cjs")):
            return False
        stem = base.rsplit(".", 1)[0]
        return (stem == "test" or stem.endswith((".test", "-test", "_test")) or stem.startswith("test-")
                or "/test/" in "/" + rel)

    @classmethod
    def affected(cls, root, files, changed):
        if not changed:
            return None, "nothing changed"
        for rel in changed:
            if rel not in files:
                return None, f"{rel} was deleted"
            if not rel.endswith(_JS_EXT):
                return None, f"{rel} is not a JavaScript file"
        js = [f for f in files if f.endswith(_JS_EXT)]
        graph = {}
        for rel in js:
            text = _read(root, rel)
            if text is None:
                return None, f"{rel} could not be read"
            d = rel.rsplit("/", 1)[0] if "/" in rel else ""
            graph[rel] = {r for r in (_js_resolve(d, s, set(files)) for s in _JS_SPEC.findall(text)) if r}
        hit, grew = set(changed), True
        while grew:
            grew = False
            for rel, deps in graph.items():
                if rel not in hit and deps & hit:
                    hit.add(rel)
                    grew = True
        all_tests = [f for f in js if cls.is_test(f)]
        targets = sorted(f for f in hit if f in all_tests)
        why = _majority(len(targets), len(all_tests), "test files")
        return (None, why) if why else (targets, None)

    @classmethod
    def baseline_command(cls, cmd, new_tests, root):
        return " ".join(["node"] + cls._flags(cmd, root) + [quote(t) for t in new_tests])


class _RelatedJS(_JS):
    """Jest and Vitest find related tests themselves, from the changed source files."""
    binary = None

    @classmethod
    def _parts(cls, cmd, root):
        inv = cls._invocation(cmd, root)
        t = _tokens(inv or "")
        if not t:
            return None
        if t[0] in ("npx", "pnpx") and len(t) > 1:
            prefix, t = [t[0], t[1]], t[2:]
        else:
            prefix, t = [t[0]], t[1:]
        if prefix[-1] != cls.binary:
            return None
        if cls.binary == "vitest" and t[:1] in (["run"], ["--run"]):
            t = t[1:]
        if any(not x.startswith("-") for x in t) or any(x.startswith(("-t", "--testNamePattern", "--grep")) for x in t):
            return None
        if prefix == [cls.binary]:
            prefix = ["npx", cls.binary]
        return prefix, t

    @classmethod
    def matches(cls, cmd, root):
        return cls._parts(cmd, root) is not None

    @staticmethod
    def is_test(rel):
        base = rel.rsplit("/", 1)[-1]
        return bool(re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", base)) or "/__tests__/" in "/" + rel

    @staticmethod
    def affected(root, files, changed):
        if not changed:
            return None, "nothing changed"
        for rel in changed:
            if rel not in files:
                return None, f"{rel} was deleted"
            if not rel.endswith(_JS_EXT):
                return None, f"{rel} is not a JavaScript/TypeScript file"
        return sorted(changed), None


class Jest(_RelatedJS):
    name, binary = "jest", "jest"

    @classmethod
    def subset_command(cls, cmd, targets, changed=None, root="."):
        prefix, flags = cls._parts(cmd, root)
        return " ".join(prefix + flags + ["--bail", "--passWithNoTests", "--findRelatedTests"]
                        + [quote(t) for t in targets])

    @classmethod
    def baseline_command(cls, cmd, new_tests, root):
        prefix, flags = cls._parts(cmd, root)
        return " ".join(prefix + flags + ["--runTestsByPath"] + [quote(t) for t in new_tests])


class Vitest(_RelatedJS):
    name, binary = "vitest", "vitest"

    @classmethod
    def subset_command(cls, cmd, targets, changed=None, root="."):
        prefix, flags = cls._parts(cmd, root)
        return " ".join(prefix + ["related", "--run", "--bail=1", "--passWithNoTests"] + flags
                        + [quote(t) for t in targets])

    @classmethod
    def baseline_command(cls, cmd, new_tests, root):
        prefix, flags = cls._parts(cmd, root)
        return " ".join(prefix + ["run"] + flags + [quote(t) for t in new_tests])


# ----------------------------------------------------------------------------------- Rust

class CargoTest:
    name, language, fail_fast = "cargo test", "rust", False
    no_tests_exit = ()

    @staticmethod
    def matches(cmd, root):
        t = _tokens(cmd)
        return bool(t) and t[:2] == ["cargo", "test"] and all(x.startswith("-") for x in t[2:]) \
            and not any(x in ("--test", "--lib", "--bin", "--doc") for x in t[2:])

    @staticmethod
    def is_test(rel):
        return rel.startswith("tests/") and rel.endswith(".rs") and rel.count("/") == 1

    @staticmethod
    def affected(root, files, changed):
        return None, "Rust compiles the whole crate, so fail-fast isn't offered"

    @staticmethod
    def baseline_command(cmd, new_tests, root):
        t = _tokens(cmd)
        names = [r[len("tests/"):-3] for r in new_tests]
        return " ".join(["cargo", "test"] + [quote(x) for x in t[2:]]
                        + sum([["--test", quote(n)] for n in names], []))

    @staticmethod
    def classify(code, out, new_tests):
        names = ", ".join(new_tests)
        if re.search(r"^error\[E\d+\]|could not compile", out, re.M):  # not "error: test failed, to rerun ..."
            return "missing", ("the new tests don't compile against the original code; that shows they need new "
                               "code, not that they reproduce the bug")
        if code == 0:
            return "fail", f"the new tests ({names}) already pass on the original code, so they don't reproduce the bug"
        if "test result: FAILED" in out:
            return "ok", f"the new tests ({names}) fail on the original code"
        return "missing", f"the new tests didn't run cleanly on the original code (exit {code})"


RUNNERS = (Pytest, Unittest, GoTest, NodeTest, Jest, Vitest, CargoTest)
LANGUAGE_NAMES = {"python": "Python", "go": "Go", "javascript": "JavaScript/TypeScript", "rust": "Rust"}


def for_command(cmd, root):
    """The adapter for a plain invocation of a supported runner, or None."""
    if "{holdout}" in cmd:
        return None
    for r in RUNNERS:
        try:
            if r.matches(cmd, root):
                return r
        except Exception:
            continue
    return None


def subset_command(runner, cmd, targets, root):
    if runner is NodeTest:
        return "node " + " ".join(NodeTest._flags(cmd, root) + [quote(t) for t in targets])
    if runner in (Jest, Vitest):
        return runner.subset_command(cmd, targets, root=root)
    return runner.subset_command(cmd, targets)


def proof_file(runner, rel):
    """Whether a new file is passed to the runner in the fails-on-original-code run."""
    return runner.proof_file(rel) if hasattr(runner, "proof_file") else runner.is_test(rel)


def baseline_check(checks, root):
    """(check, runner) for the first contract check whose runner can prove fails-on-original-code."""
    for c in checks:
        r = for_command(c["run"], root)
        if r is not None:
            return c, r
    return None, None


def needs_node_modules(runner):
    return runner in (NodeTest, Jest, Vitest)
