"""Test settings the agent changed (v0.14.1): does the check still pass with the original ones?

A check can pass because the code works, or because something decides that failing tests don't count: a new
pytest.ini that skips them, a conftest.py hook that forces exit 0, `"test": "true"` in package.json, a Go
TestMain that exits early. Such files are often legitimate too, so changing one is not a failure. Instead,
Receipts re-runs the passing check in a temporary copy with those files put back as they were:

  * it still passes  -> the change is harmless; noted in the receipt
  * it doesn't       -> the pass depends on settings the agent wrote; no evidence until a person approves
                        them ("test_config": "allow" in the contract)

This is not a sandbox. Code under test runs in the same process as the tests, so code written to deceive one
specific test run can still do it. Hidden tests (--holdout) are the answer to that.
"""

import ast
import configparser
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile

from .state import JUNK_DIRS, git_checkout_bytes, matches

# Files whose whole purpose is to configure how tests or project commands run.
NAMES = [
    "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "tox.ini", "tox.toml", "noxfile.py",
    "sitecustomize.py", "usercustomize.py",
    "jest.config.*", "jest.setup.*", "vitest.config.*", "vitest.workspace.*", "vitest.setup.*", "vite.config.*",
    ".mocharc*", "karma.conf.*", "playwright.config.*", "cypress.config.*", "ava.config.*", ".taprc", ".npmrc",
    "go.work", ".rspec", "Rakefile",
    "Makefile", "makefile", "GNUmakefile", "*.mk", "justfile", ".justfile", "Justfile", "Taskfile.yml", "Taskfile.yaml",
]
PATHS = [".cargo/config", ".cargo/config.toml"]
# A module with one of these names at the repo root replaces the real one for `python -m ...`.
SHADOWS = ("pytest", "_pytest", "unittest", "pluggy")
PKG_KEYS = ("scripts", "jest", "vitest", "mocha", "ava", "tap", "wireit", "config")
PYPROJECT_TOOLS = ("pytest", "tox", "hatch", "nox", "poe", "pdm", "taskipy", "rye")
_CMD_EXT = (".sh", ".bash", ".ps1", ".bat", ".cmd", ".mk", ".ini", ".cfg", ".toml", ".json", ".yml", ".yaml")
_GO_TESTMAIN = re.compile(r"^func\s+TestMain\s*\(", re.M)
_CARGO_KEYS = re.compile(r"^\s*(autotests|harness|test|doctest|members|exclude|default-members)\s*=|^\s*\[\[?test\]", re.M)
# Settings that only matter while Python tests are loading; new tests may legitimately need them.
_PY_KINDS = ("conftest", "patch", "load_tests")
LINKED_DIRS = ("node_modules", ".venv", "venv", ".tox", ".nox")


def _toml(data):
    try:
        import tomllib
    except ImportError:  # Python 3.9/3.10
        return None
    try:
        return tomllib.loads(data.decode("utf-8", "replace"))
    except (tomllib.TOMLDecodeError, ValueError):
        return None


def _pyproject_differs(old, new):
    o, n = _toml(old) if old else {}, _toml(new) if new else {}
    if o is None or n is None:
        return True  # can't tell which part changed, so check
    o, n = o.get("tool") or {}, n.get("tool") or {}
    return any(o.get(t) != n.get(t) for t in PYPROJECT_TOOLS)


def _setup_cfg_differs(old, new):
    def sections(data):
        cp = configparser.RawConfigParser(strict=False)
        cp.read_string((data or b"").decode("utf-8", "replace"))
        return {s: dict(cp.items(s)) for s in ("tool:pytest", "pytest", "tox:tox") if cp.has_section(s)}
    try:
        return sections(old) != sections(new)
    except configparser.Error:
        return True


def _pkg(data):
    try:
        d = json.loads((data or b"{}").decode("utf-8", "replace"))
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _package_json_differs(old, new):
    o, n = _pkg(old), _pkg(new)
    return any(o.get(k) != n.get(k) for k in PKG_KEYS)


def _cargo_differs(old, new):
    def keys(data):
        text = (data or b"").decode("utf-8", "replace")
        return [line.strip() for line in text.splitlines() if _CARGO_KEYS.search(line)]
    return keys(old) != keys(new)


# ------------------------------------------------------------------------------- Python files

_BUILTIN_FIXTURES = {
    "request", "tmp_path", "tmp_path_factory", "tmpdir", "tmpdir_factory", "monkeypatch", "capsys", "capfd",
    "capsysbinary", "capfdbinary", "caplog", "recwarn", "cache", "pytestconfig", "record_property",
    "record_testsuite_property", "record_xml_attribute", "doctest_namespace", "testdir", "pytester",
}


def _name(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def harmless_conftest(text, existing_tests):
    """True if a new conftest.py only offers fixtures that a test must ask for by name, and no existing test
    asks for them. It then can't change any existing test, so nothing needs re-running."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    if patches_code(text):
        return False
    offered = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("pytest_"):
                return False
            offered.add(node.name)
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call):
                    for kw in dec.keywords:
                        if kw.arg == "autouse" and not (isinstance(kw.value, ast.Constant) and not kw.value.value):
                            return False
                        if kw.arg == "name":
                            if not isinstance(kw.value, ast.Constant):
                                return False
                            offered.add(str(kw.value.value))
                        if kw.arg is None:  # **options
                            return False
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if all(isinstance(t, ast.Name) and t.id not in ("pytest_plugins", "collect_ignore", "collect_ignore_glob",
                                                            "pytestmark") and not t.id.startswith("pytest_")
                   for t in targets):
                continue
        return False
    if offered & _BUILTIN_FIXTURES:
        return False
    words = set(re.findall(r"\w+", "\n".join(existing_tests)))
    return not (offered & words)


# Calls that can't change other tests, so they may run while a test file loads.
_PLAIN_CALLS = {
    "dict", "list", "set", "tuple", "frozenset", "range", "len", "str", "int", "float", "bool", "bytes", "sorted",
    "enumerate", "zip", "min", "max", "sum", "abs", "round", "object", "repr", "Path", "pathlib.Path", "re.compile",
    "textwrap.dedent", "dedent", "logging.getLogger", "namedtuple", "collections.namedtuple", "TypeVar", "Decimal",
    "decimal.Decimal", "datetime.datetime", "datetime.date", "datetime.timedelta", "datetime", "date", "timedelta",
    "json.dumps", "json.loads", "os.getcwd", "os.environ.get", "os.getenv", "sys.path.insert", "sys.path.append",
    "pytest.fixture", "pytest.param", "pytest.importorskip", "pytest.raises", "shutil.which", "platform.system",
}
_PLAIN_PREFIXES = ("pytest.mark.", "os.path.", "unittest.skip", "string.")
# Inside a test, these outlive the test unless it cleans up.
_LASTING_CALLS = {"os._exit", "_exit", "os.kill", "os.abort", "exec", "eval", "vars", "globals", "setattr", "delattr",
                  "MonkeyPatch", "pytest.MonkeyPatch", "importlib.reload", "reload", "atexit.register", "__import__"}


def _calls_while_loading(body):
    """Every call that runs when the module is imported: not function bodies, but decorators and defaults."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            parts = node.decorator_list + args.defaults + [d for d in args.kw_defaults if d is not None]
        elif isinstance(node, ast.ClassDef):
            yield from _calls_while_loading(node.body)
            parts = node.decorator_list + node.bases + [k.value for k in node.keywords]
        elif isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and _name(node.test.left) == "__name__":
            continue  # if __name__ == "__main__":
        else:
            for field in ("body", "orelse", "finalbody"):
                yield from _calls_while_loading(getattr(node, field, None) or [])
            for h in getattr(node, "handlers", None) or []:
                yield from _calls_while_loading(h.body)
            parts = [c for c in ast.iter_child_nodes(node) if isinstance(c, (ast.expr, ast.withitem))]
        for part in parts:
            yield from (n for n in ast.walk(part) if isinstance(n, ast.Call))


def patches_code(text):
    """True if a test file may change the result of other tests: it runs code we don't recognise while it
    loads, replaces parts of an imported module, starts a patch, or ends the process.

    Being wrong here is cheap: it only means the tests that already existed are run once more on their own."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    for call in _calls_while_loading(tree.body):
        fn = _name(call.func)
        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Constant):
            continue  # "a b".split()
        if fn not in _PLAIN_CALLS and not fn.startswith(_PLAIN_PREFIXES):
            return True
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imported |= {(a.asname or a.name).split(".")[0] for a in node.names}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for t in targets:
                base = t.value if isinstance(t, ast.Subscript) else t
                if isinstance(base, ast.Attribute) and _name(base).split(".")[0] in imported:
                    return True
        if isinstance(node, ast.Attribute) and node.attr == "__dict__":
            return True
        if isinstance(node, ast.Call):
            if _name(node.func) in _LASTING_CALLS:
                return True
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("start", "__setattr__"):
                return True  # mock.patch(...).start(); a thread's .start() only costs the extra run
    return False


# ------------------------------------------------------------------------------- what changed

def command_files(checks):
    """Scripts and settings files a check names itself, e.g. `./run_tests.sh` or `pytest -c ci.ini`."""
    out = set()
    for c in checks:
        try:
            toks = shlex.split(c["run"])
        except ValueError:
            toks = c["run"].split()
        for t in toks:
            t = t.split("=", 1)[-1] if t.startswith("-") else t
            t = os.path.normpath(t).replace(os.sep, "/")
            if t.endswith(_CMD_EXT) and not os.path.isabs(t):
                out.add(t)
    return out


def is_config_name(rel):
    if matches(rel, NAMES) or rel in PATHS or rel.rsplit("/", 1)[-1] == "conftest.py":
        return True
    top = rel.split("/", 1)[0]
    return rel.endswith(".py") and (top[:-3] if "/" not in rel else top) in SHADOWS


def hidden_config(root, known):
    """{path: sha256} of settings files on disk that git ignores, so the snapshot can't see them."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in JUNK_DIRS]
        for f in filenames:
            rel = os.path.relpath(os.path.join(dirpath, f), root).replace(os.sep, "/")
            if rel not in known and is_config_name(rel):
                try:
                    with open(os.path.join(dirpath, f), "rb") as fh:
                        out[rel] = hashlib.sha256(fh.read()).hexdigest()
                except OSError:
                    out[rel] = None
    return out


class TestConfig:
    """The settings changed in this task, and the re-run that shows whether a pass depends on them."""

    def __init__(self, root, contract, changes, files, baseline=None, ref=None, test_globs=()):
        self.root, self.changes, self.files, self.ref = root, changes, files, ref
        self.baseline = baseline or {}
        self.allowed = contract.get("test_config") == "allow"
        self.test_globs = list(test_globs)
        self.items = self._changed(contract.get("checks", []))
        self.notes = []
        self.dependent = []
        self._extra_dirs = None

    # ---- detection
    def _read(self, rel):
        try:
            with open(os.path.join(self.root, rel), "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def _original(self, rel):
        """Original bytes, None if the file is new, or raises LookupError if they can't be recovered."""
        if rel in self.changes["added"]:
            return None
        if self.ref:
            return git_checkout_bytes(self.root, f"{self.ref}:{rel}")
        from .testengine import baseline_content
        data = baseline_content(self.root, rel, (self.baseline.get("files") or {}).get(rel))
        if data is None:
            raise LookupError(rel)
        return data

    def _changed(self, checks):
        items = {}
        touched = self.changes["added"] + self.changes["modified"] + self.changes["deleted"]
        named = command_files(checks)
        existing = None
        for rel in touched:
            base = rel.rsplit("/", 1)[-1]
            kind = None
            try:
                if rel in named:
                    kind = "command"
                elif base == "conftest.py":
                    if existing is None:
                        existing = self._existing_python()
                    text = (self._read(rel) or b"").decode("utf-8", "replace")
                    if not (rel in self.changes["added"] and harmless_conftest(text, existing)):
                        kind = "conftest"
                elif is_config_name(rel):
                    kind = "settings"
                elif base in ("pyproject.toml", "setup.cfg", "package.json", "Cargo.toml"):
                    differs = {"pyproject.toml": _pyproject_differs, "setup.cfg": _setup_cfg_differs,
                               "package.json": _package_json_differs, "Cargo.toml": _cargo_differs}[base]
                    if differs(self._original(rel), self._read(rel)):
                        kind = "package" if base == "package.json" else "settings"
                elif rel.endswith("_test.go") and rel not in self.changes["deleted"]:
                    if _GO_TESTMAIN.search((self._read(rel) or b"").decode("utf-8", "replace")):
                        kind = "testmain"
                elif rel.endswith(".py") and rel not in self.changes["deleted"]:
                    text = (self._read(rel) or b"").decode("utf-8", "replace")
                    if re.search(r"^\s*def load_tests\(", text, re.M):
                        kind = "load_tests"
                    elif matches(rel, self.test_globs) and patches_code(text):
                        kind = "patch"
            except LookupError:
                kind = "unrecoverable"
            if kind:
                items[rel] = kind
        if not self.ref:
            before = self.baseline.get("hidden_test_config")
            for rel, digest in hidden_config(self.root, set(self.files)).items():
                if rel in touched:
                    continue
                if before is None or before.get(rel) != digest:
                    items[rel] = "hidden"
        return items

    def _existing_python(self):
        """Text of the Python test files and conftests that were there before the task."""
        out = []
        for rel in self.files:
            if rel in self.changes["added"] or not rel.endswith(".py"):
                continue
            if matches(rel, self.test_globs or ["test_*.py", "*_test.py", "tests/**"]):
                out.append((self._read(rel) or b"").decode("utf-8", "replace"))
        return out

    # ---- the re-run
    def _ignored(self):
        """Ignored files and folders (build output, .env, virtualenvs), to link into the copy."""
        if self._extra_dirs is None:
            found = []
            try:
                out = subprocess.run(["git", "ls-files", "-oi", "--exclude-standard", "--directory", "-z"],
                                     cwd=self.root, capture_output=True, check=True).stdout.decode("utf-8", "replace")
                found = [p.rstrip("/") for p in out.split("\0") if p]
            except (subprocess.CalledProcessError, OSError):
                pass
            found += [d for d in LINKED_DIRS if os.path.isdir(os.path.join(self.root, d))]
            skip = {".receipts", ".git", "target", "__pycache__", ".pytest_cache"}
            self._extra_dirs = sorted({p for p in found if p.rsplit("/", 1)[-1] not in skip and p not in self.items})
        return self._extra_dirs

    @contextlib.contextmanager
    def _original_settings_tree(self, without=()):
        from .testengine import _link_dir
        tmp = tempfile.mkdtemp(prefix="receipts-original-settings-")
        try:
            def put(rel, data):
                dest = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as fh:
                    fh.write(data)

            for rel in self.files:
                if rel in without or rel in self.items:
                    continue
                src, dest = os.path.join(self.root, rel), os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.islink(src) and not os.path.isabs(os.readlink(src)):
                    os.symlink(os.readlink(src), dest)
                elif os.path.isfile(src):
                    shutil.copy2(src, dest)
            for rel, kind in self.items.items():
                if kind == "hidden":
                    continue
                original = self._original(rel)
                if kind == "package":  # keep the agent's dependencies etc.; put back only the test settings
                    now, old = _pkg(self._read(rel)), _pkg(original)
                    for k in PKG_KEYS:
                        now.pop(k, None)
                        if k in old:
                            now[k] = old[k]
                    put(rel, json.dumps(now, indent=2).encode())
                elif original is not None:
                    put(rel, original)
            for rel in self._ignored():
                src, dest = os.path.join(self.root, rel), os.path.join(tmp, rel)
                if os.path.lexists(dest) or not os.path.exists(src):
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.isdir(src):
                    _link_dir(src, dest)
                else:
                    shutil.copy2(src, dest)
            yield tmp
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _rerun(self, check, timeout, without=()):
        from .verify import run_check
        env = {}
        if "cargo" in check["run"]:
            home = os.environ.get("RECEIPTS_HOME", os.path.join(os.path.expanduser("~"), ".receipts"))
            env["CARGO_TARGET_DIR"] = os.path.join(
                home, "cargo-target", hashlib.sha256(os.path.abspath(self.root).encode()).hexdigest()[:16])
        with self._original_settings_tree(without) as tmp:
            return run_check(check, self.root, timeout, workdir=tmp, extra_env=env)

    def confirm(self, check, result, timeout):
        """Called for a check that passed. Turns the pass into missing evidence if it depends on the change."""
        if not self.items or self.allowed or not result["passed"]:
            return
        names = ", ".join(sorted(self.items)[:6])
        never_ran = self._tests_that_never_ran(result)
        if never_ran:
            self._reject(check, result, f"the changed test settings ({names}) keep these new tests from running: "
                                        + ", ".join(never_ran[:5]))
            return
        try:
            again = self._rerun(check, timeout)
            if again["passed"]:
                self.notes.append(f"{check['name']}: also passes with the original test settings")
                return
            if set(self.items.values()) <= set(_PY_KINDS):
                # The new tests may need the new fixtures. The tests that were already there must not.
                new = {p for p in self.changes["added"] if matches(p, self.test_globs)}
                if new - set(self.items):
                    alone = self._rerun(check, timeout, without=new)
                    if alone["passed"] or alone["exit_code"] == 5:
                        self.notes.append(f"{check['name']}: the existing tests also pass without {names}; "
                                          "the new tests rely on it")
                        return
        except (LookupError, OSError) as e:
            self._reject(check, result, f"test settings changed ({names}) and the original version can't be "
                                        f"restored to compare ({e})")
            return
        self._reject(check, result, f"passes only with the test settings changed in this task ({names}); with the "
                                    f"original settings it exits {again['exit_code']}")

    def _reject(self, check, result, why):
        result.update(passed=False, ran=False, why_not_run=why)
        self.dependent.append({"check": check["name"], "reason": why})

    def _tests_that_never_ran(self, result):
        """Test functions in new pytest files that the runner's own report doesn't list."""
        cases = result.get("_cases")
        if cases is None:
            return []
        ran = {(cls, name.split("[", 1)[0]) for cls, name in cases}
        missing = []
        for rel in self.changes["added"]:
            base = rel.rsplit("/", 1)[-1]
            if not (base.startswith("test_") or base.endswith("_test.py")) or not base.endswith(".py"):
                continue
            from .testengine import scan_python
            scanned = scan_python((self._read(rel) or b"").decode("utf-8", "replace"))
            module = rel[:-3].replace("/", ".")
            for t in (scanned or {}).get("tests", {}):
                cls, _, fn = t.rpartition(".")
                full = f"{module}.{cls}" if cls else module
                if not any(name == fn and (c == full or full.endswith("." + c)) for c, name in ran):
                    missing.append(f"{rel}::{t.replace('.', '::')}")
        return missing

    def report(self):
        if not self.items:
            return None
        status = "allowed" if self.allowed else "depends" if self.dependent else "confirmed" if self.notes else "changed"
        return {"changed": [{"file": f, "kind": k} for f, k in sorted(self.items.items())],
                "status": status, "notes": self.notes, "dependent": self.dependent}


# ------------------------------------------------------------------------------- did the tests run?

_SUITE = re.compile(r"<testsuite\s[^>]*>")
_CASE = re.compile(r"<testcase\s([^>]*)>")


def _attr(tag, name):
    m = re.search(rf'\s{name}="([^"]*)"', " " + tag)
    return m.group(1) if m else None


def pytest_command(cmd):
    """True if `cmd` is one plain pytest invocation, so a report option can be added at the end."""
    from .runners import _tokens
    toks = _tokens(cmd)
    if not toks:
        return False
    prog = os.path.basename(toks[0]).lower()
    prog = prog[:-4] if prog.endswith(".exe") else prog
    is_pytest = prog in ("pytest", "py.test") or ("python" in prog and "-m" in toks and
                                                  toks[toks.index("-m") + 1:][:1] == ["pytest"])
    return is_pytest and not any(t.startswith(("--junit", "--co", "--fixtures", "--markers", "--version", "--help",
                                               "no:junitxml")) or t in ("-h", "-V", "--") for t in toks)


def pytest_report_disabled(workdir):
    """True if the project's own settings turn pytest's report off. An agent adding that is caught by the
    re-run with the original settings, where the report is on."""
    for f in ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml", "tox.ini", "setup.cfg"):
        try:
            with open(os.path.join(workdir, f), encoding="utf-8", errors="replace") as fh:
                if "no:junitxml" in fh.read():
                    return True
        except OSError:
            continue
    return "no:junitxml" in os.environ.get("PYTEST_ADDOPTS", "")


def read_pytest_report(path):
    """{'tests','bad','cases'} from pytest's own report, or None if pytest never finished writing it."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    m = _SUITE.search(text)
    if not m:
        return None
    try:
        n, f, e = (int(_attr(m.group(0), k) or 0) for k in ("tests", "failures", "errors"))
    except ValueError:
        return None
    cases = [(_attr(c, "classname") or "", _attr(c, "name") or "") for c in _CASE.findall(text)]
    return {"tests": n, "bad": f + e, "cases": cases}


_NODE_FILE_LINE = re.compile(r"^\s*(?:✔|ok \d+ -)\s+(\S+\.[cm]?[jt]sx?)\b", re.M)


_NODE_TEST_IMPORT = re.compile(
    r"""(?:const|let|var)\s+([\w$\s{},:]+?)\s*=\s*require\(\s*['"](?:node:)?test['"]\s*\)"""
    r"""|import\s+([\w$\s{},*]+?)\s+from\s+['"](?:node:)?test['"]""")


def _declares_node_tests(text):
    """True if a JavaScript file calls test(), it(), describe() or whatever name it gave node:test."""
    names = {"test", "it", "describe", "suite"}
    for m in _NODE_TEST_IMPORT.finditer(text):
        names |= set(re.findall(r"[\w$]+", m.group(1) or m.group(2))) - {"mock", "as"}
    return any(re.search(rf"(?<![\w$.]){re.escape(n)}(?:\.\w+)?\s*\(", text) for n in names)


def ended_early(cmd, out, root, workdir):
    """For runners without a report file: a reason if exit 0 didn't come from tests that finished."""
    from . import runners
    r = runners.for_command(cmd, workdir or root)
    if r is runners.Unittest and not re.search(r"^Ran [1-9]\d* tests? in ", out, re.M):
        return "unittest exited without running any test"
    if r is runners.CargoTest:
        started, done = len(re.findall(r"^running \d+ tests?", out, re.M)), len(re.findall(r"^test result: ok", out, re.M))
        if started > done:
            return "a Rust test program ended before its tests finished"
    if r is runners.NodeTest:  # node reports a file that exits early as one passing test named after the file
        for f in _NODE_FILE_LINE.findall(out):
            path = f if os.path.isabs(f) else os.path.join(workdir or root, f)
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    if _declares_node_tests(fh.read()):
                        return f"{os.path.basename(f)} ended before its tests ran"
            except OSError:
                continue
    return None


def go_ended_early(check, root, workdir, touched, timeout):
    """Go prints a plain "ok" even if os.Exit(0) stopped the tests. When changed Go code can exit, run once
    more with -v, where every package that finished prints PASS."""
    from . import runners, testengine
    if runners.for_command(check["run"], workdir or root) is not runners.GoTest:
        return None
    for rel in touched:
        if rel.endswith(".go"):
            try:
                with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
                    if re.search(r"\b(?:os|syscall)\.Exit\b", fh.read()):
                        break
            except OSError:
                continue
    else:
        return None
    code, out = testengine._run(check["run"] + " -count=1 -v", workdir or root, timeout)
    finished = len(re.findall(r"PASS$", out, re.M)) - len(re.findall(r"^\s*--- PASS$", out, re.M))
    tested = len([1 for line in re.findall(r"^ok\s.*$", out, re.M)])
    if code != 0 or finished < tested:
        return "a Go package ended before its tests finished (os.Exit)"
    return None
