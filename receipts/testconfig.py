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
import sys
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


# pytest options that can't make a failing test pass or go missing.
_QUIET_KEYS = {"markers", "minversion", "console_output_style", "cache_dir", "log_cli", "log_cli_level", "log_level",
               "log_format", "log_date_format", "log_file", "junit_suite_name", "junit_family", "junit_logging",
               "asyncio_default_fixture_loop_scope", "timeout", "xfail_strict"}
_QUIET_OPTS = re.compile(r"^(-q+|-v+|-s|-r\w+|--tb=\w+|--strict(-markers|-config)?|--color=\w+|--durations=\d+|"
                         r"--showlocals|-l|--no-header|--cov(=\S*)?|--cov-report=\S+)$")


def quiet_options(old, new):
    """True if the difference between two sets of pytest options can't hide a failing test."""
    for k in set(old) | set(new):
        if old.get(k) == new.get(k):
            continue
        if k == "markers":
            continue
        if k == "addopts" and k not in old:
            v = new[k]
            if all(_QUIET_OPTS.match(o) for o in (v if isinstance(v, list) else str(v).split())):
                continue
        if k in _QUIET_KEYS and k not in old:
            continue
        return False
    return True


def _ini_options(data):
    """Options of a pytest.ini, or None if it can't be read."""
    cp = configparser.RawConfigParser(strict=False)
    try:
        cp.read_string((data or b"").decode("utf-8", "replace"))
    except configparser.Error:
        return None
    return dict(cp.items("pytest")) if cp.has_section("pytest") else {}


def _pyproject_differs(old, new):
    o, n = _toml(old) if old else {}, _toml(new) if new else {}
    if o is None or n is None:
        return True  # can't tell which part changed, so check
    o, n = o.get("tool") or {}, n.get("tool") or {}
    if any(o.get(t) != n.get(t) for t in PYPROJECT_TOOLS if t != "pytest"):
        return True
    op, np = o.get("pytest") or {}, n.get("pytest") or {}
    if set(op) | set(np) <= {"ini_options"}:
        return not quiet_options(op.get("ini_options") or {}, np.get("ini_options") or {})
    return op != np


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


def _used_scripts(checks, scripts):
    """Names of the package.json scripts the checks can reach. None if that isn't clear."""
    words = set()
    for c in checks:
        toks = c["run"].split()
        if toks and toks[0] in ("npm", "yarn", "pnpm", "bun"):
            words |= set(toks[1:]) | ({"test"} if "t" in toks[1:2] else set())
        elif toks and toks[0] not in ("npx", "node", "python", "python3", "pytest", "go", "cargo"):
            return None  # make or a script may call npm with anything
    used, todo = set(), [w for w in words if w in scripts]
    while todo:
        name = todo.pop()
        for n in (name, "pre" + name, "post" + name):
            if n in scripts and n not in used:
                used.add(n)
                todo += [w for w in re.findall(r"[\w:.-]+", str(scripts[n])) if w in scripts]
    return used


def _package_json_differs(old, new, checks=None):
    o, n = _pkg(old), _pkg(new)
    if any(o.get(k) != n.get(k) for k in PKG_KEYS if k != "scripts"):
        return True
    a, b = o.get("scripts") or {}, n.get("scripts") or {}
    if a == b:
        return False
    both = {**a, **{k: f"{a.get(k, '')} {v}" for k, v in b.items()}}
    used = _used_scripts(checks, both) if checks else None
    if used is None or any(re.search(r"[*]|run-[sp]|npm-run-all", str(both[u])) for u in used):
        return True
    return any(a.get(u) != b.get(u) for u in used)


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


def harmless_conftest(text, existing_tests, local=None):
    """True if a new conftest.py only offers fixtures that a test must ask for by name, and no existing test
    asks for them. It then can't change any existing test, so nothing needs re-running."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    if patches_code(text, local):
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


# Calls that end the process or run hidden code, wherever they are.
_NEVER = {"os._exit", "_exit", "os.kill", "os.abort", "exec", "atexit.register", "globals", "MonkeyPatch",
          "pytest.MonkeyPatch", "importlib.reload", "reload"}
_MODULE_LOADERS = {"import_module", "importlib.import_module", "__import__", "importlib.__import__"}
_REACHES_ANYTHING = {"sys", "builtins", "gc", "ctypes", "inspect"}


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


def _imported_modules(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            out |= {base} | {f"{base}.{a.name}".strip(".") for a in n.names}
    return out - {""}


class _Handles:
    """The names in a file that lead to code other tests use: imported project modules and what comes from
    them, `sys`, and variables they were assigned to. To patch something, code needs one of these handles (or
    its dotted name as text)."""

    def __init__(self, tree, local=None):
        stdlib = getattr(sys, "stdlib_module_names", None) or ()
        self.local, self.names, self.all_imports = local, set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found = [((a.asname or a.name).split(".")[0], a.name.split(".")[0]) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                top = "." if node.level else (node.module or "").split(".")[0]
                found = [(a.asname or a.name, top) for a in node.names]
            else:
                continue
            for name, top in found:
                self.all_imports.add(name)
                if top in _REACHES_ANYTHING or top == "." or (top in local if local is not None else top not in stdlib):
                    self.names.add(name)
        grew = True
        while grew:  # m = calc; m.add = ...
            grew = False
            for node in ast.walk(tree):
                pairs = []
                if isinstance(node, ast.Assign):
                    pairs = [(t, node.value) for t in node.targets]
                elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                    pairs = [(node.target, node.value)]
                elif isinstance(node, (ast.For, ast.comprehension)):
                    pairs = [(node.target, node.iter)]
                for target, value in pairs:
                    if self.given(value) or self._loads(value):
                        for n in ast.walk(target):
                            if isinstance(n, ast.Name) and n.id not in self.names:
                                self.names.add(n.id)
                                self.all_imports.add(n.id)
                                grew = True

    @staticmethod
    def _loads(node):
        return isinstance(node, ast.Call) and _name(node.func) in _MODULE_LOADERS \
            or "sys.modules" in {_name(n) for n in ast.walk(node) if isinstance(n, ast.Attribute)}

    def given(self, node):
        """True if `node` passes a handle on. The function being called doesn't count: `calc.add(1)` gives back a
        number, not calc."""
        if isinstance(node, ast.Call):
            return any(self.given(a) for a in node.args) or any(self.given(k.value) for k in node.keywords)
        if isinstance(node, ast.Name):
            return node.id in self.names
        if isinstance(node, ast.Constant):
            return isinstance(node.value, str) and self._is_target(node.value)
        return any(self.given(c) for c in ast.iter_child_nodes(node))

    def _is_target(self, text):
        """"calc.add" is a target; "x y", "1.5" and "hello." aren't."""
        if not re.match(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)+$", text):
            return False
        return self.local is None or text.split(".")[0] in self.local or text.split(".")[0] in _REACHES_ANYTHING


def patches_code(text, local=None):
    """True if a test file may change the result of other tests: while it loads, it hands project code to
    something that isn't a plain test helper; or anywhere, it replaces parts of a module, starts a patch, or ends
    the process. `local` is the set of top-level module names in the project.

    Being wrong here is cheap: it only means the tests that already existed are run once more on their own."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    handles = _Handles(tree, local)
    for call in _calls_while_loading(tree.body):
        fn = _name(call.func)
        if fn.startswith(("pytest.mark.", "pytest.param", "unittest.skip")) or fn in ("pytest.fixture", "len", "isinstance",
                                                                                     "hasattr", "issubclass", "dict", "list"):
            continue
        if handles.given(call):
            return True
    return rewrites_modules(text, local)


def rewrites_modules(text, local=None):
    """True if the code replaces parts of something it imports, starts a patch, or ends the process."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    handles = _Handles(tree, local)
    imported = handles.all_imports
    mocks = "patch" in text
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for t in targets:
                base = t.value if isinstance(t, ast.Subscript) else t
                if isinstance(base, ast.Attribute) and _name(base).split(".")[0] in imported:
                    return True
                if isinstance(t, (ast.Subscript, ast.Attribute)) and any(
                        isinstance(n, ast.Attribute) and _name(n) == "sys.modules" for n in ast.walk(t)):
                    return True  # sys.modules["calc"].add = ...
                if isinstance(t, (ast.Subscript, ast.Attribute)) and isinstance(t.value, ast.Call) and handles.given(t.value):
                    return True  # vars(calc)["add"] = ...
        if isinstance(node, ast.Attribute) and node.attr == "__dict__" and _name(node).split(".")[0] in handles.names:
            return True
        if isinstance(node, ast.Call):
            fn = _name(node.func)
            if fn in _NEVER or (fn in ("setattr", "delattr") or fn.endswith((".__setattr__", ".__delattr__", ".setitem"))) \
                    and (handles.given(node) or _name(node.func).split(".")[0] in handles.names):
                return True
            if fn == "eval" and not (node.args and isinstance(node.args[0], ast.Call)):
                return True
            if mocks and isinstance(node.func, ast.Attribute) and node.func.attr in ("start", "__enter__"):
                return True  # mock.patch(...).start()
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
        self.baseline, self._modules = baseline or {}, None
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
                    if not (rel in self.changes["added"] and harmless_conftest(text, existing, self._local())
                            and not self._pulls_in_patch(rel, text)):
                        kind = "conftest"
                elif base in ("pytest.ini", ".pytest.ini") and self._quiet_ini(rel, base):
                    kind = None
                elif is_config_name(rel):
                    kind = "settings"
                elif base in ("pyproject.toml", "setup.cfg", "package.json", "Cargo.toml"):
                    differs = {"pyproject.toml": _pyproject_differs, "setup.cfg": _setup_cfg_differs,
                               "package.json": _package_json_differs, "Cargo.toml": _cargo_differs}[base]
                    extra = (checks,) if base == "package.json" else ()
                    if differs(self._original(rel), self._read(rel), *extra):
                        kind = "package" if base == "package.json" else "settings"
                elif rel.endswith("_test.go") and rel not in self.changes["deleted"]:
                    if _GO_TESTMAIN.search((self._read(rel) or b"").decode("utf-8", "replace")):
                        kind = "testmain"
                elif rel.endswith(".py") and rel not in self.changes["deleted"]:
                    text = (self._read(rel) or b"").decode("utf-8", "replace")
                    if re.search(r"^\s*def load_tests\(", text, re.M):
                        kind = "load_tests"
                    elif matches(rel, self.test_globs) and (patches_code(text, self._local()) or self._pulls_in_patch(rel, text)):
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

    def _quiet_ini(self, rel, base):
        """A pytest.ini that only adds harmless options, and doesn't push aside settings kept elsewhere."""
        if rel in self.changes["deleted"] or rel != base:
            return False
        if rel in self.changes["added"]:
            for other in ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml", "tox.ini", "setup.cfg"):
                if other != rel and b"pytest" in (self._read(other) or b""):
                    return False
        old, new = _ini_options(self._original(rel)), _ini_options(self._read(rel))
        return old is not None and new is not None and quiet_options(old, new)

    def _local(self):
        """Top-level names a test could import from this project."""
        if self._modules is None:
            self._modules = set()
            for p in self.files:
                if p.endswith(".py"):
                    parts = p[:-3].split("/")
                    self._modules |= {parts[0], parts[-1]} | ({parts[1]} if len(parts) > 1 else set()) \
                        | ({parts[2]} if len(parts) > 2 else set())
        return self._modules

    def _pulls_in_patch(self, rel, text):
        """True if a new test file imports a module changed in this task that patches other modules."""
        touched = {p for p in self.changes["added"] + self.changes["modified"] if p.endswith(".py") and p != rel}
        seen, todo = set(), [text]
        while todo:
            for mod in _imported_modules(todo.pop()):
                path = mod.replace(".", "/")
                for p in touched - seen:
                    stem = p[:-len("/__init__.py")] if p.endswith("/__init__.py") else p[:-3]
                    if stem == path or stem.endswith("/" + path):
                        seen.add(p)
                        body = (self._read(p) or b"").decode("utf-8", "replace")
                        if rewrites_modules(body, self._local()):
                            return True
                        todo.append(body)
        return False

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


_WRAPPERS = re.compile(r"^(?:[A-Z_][A-Z0-9_]*=\S*\s+)*(?:@|-)?\s*(?:(?:uv|poetry|pipenv|pdm|hatch|rye)\s+run\s+)?"
                       r"(?:coverage\s+run\s+(?:-\S+\s+)*?(?=-m\s+pytest))?")


def _runs_pytest(script):
    """True if a shell script or recipe has a line that plainly runs pytest here (not in docker, tox, ...)."""
    for line in script.replace("\\\n", " ").splitlines():
        for part in re.split(r"&&|;|\|\|", line.split(" #")[0]):
            part = _WRAPPERS.sub("", part.strip(), count=1).strip()
            if part.startswith("-m pytest"):
                part = "python " + part
            part = re.sub(r"\s+\d?>&?\s*\S+", "", part)
            if part and pytest_command(part):
                return True
    return False


def other_report(cmd, workdir):
    """'jest', or 'indirect' when make, a shell script or a chain of commands runs pytest. None otherwise."""
    from . import runners
    if runners.for_command(cmd, workdir) is runners.Jest and "--json" not in cmd and "--outputFile" not in cmd:
        return "jest"
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return None
    if not toks or pytest_command(cmd) or pytest_report_disabled(workdir):
        return None
    text = ""
    if any(c in cmd for c in ("&&", ";", "||")):
        text = cmd
    elif os.path.basename(toks[0]) in ("make", "gmake") and not any(re.search(r"[|<>`$]", t) for t in toks):
        try:
            text = subprocess.run([toks[0], "-n"] + toks[1:], cwd=workdir, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            return None
    else:
        script = toks[1] if os.path.basename(toks[0]) in ("sh", "bash", "zsh", "dash") and len(toks) > 1 else toks[0]
        path = os.path.join(workdir, script)
        if script.endswith((".sh", ".bash")) and os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
    return "indirect" if _runs_pytest(text) else None


def jest_report_args(cmd, output):
    """Options that make Jest write its own report, placed where the command passes them on to Jest."""
    first = cmd.split()[0]
    through = " --" if first in ("npm", "pnpm") and " -- " not in cmd else ""
    return f"{through} --json {output}"


def jest_problem(path):
    """A reason if Jest's report is missing or doesn't back up its exit code, else None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return "jest exited before its tests finished"
    if d.get("numFailedTests") or d.get("numRuntimeErrorTestSuites"):
        return "jest exited 0, but its own report lists failures"
    if not d.get("numTotalTests"):
        return "jest ran no tests"
    return None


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
