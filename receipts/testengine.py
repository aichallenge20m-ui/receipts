"""Test engine (v0.10): is the agent's testing real?

Three deterministic checks, standard library only:

1. Test quality and weakening scan (always on, report only unless a requirement uses it).
   Looks at test files that were added or modified in the task and flags skips, xfails, `.only`,
   vacuous assertions (`assert True`), empty test bodies, tests with no assertion, and, for edited
   tests whose original content is known, removed tests or fewer assertions.

2. Fails-on-baseline proof (bug-fix regression protocol). A regression test should fail on the
   original code and pass on the fix. Receipts rebuilds the original tree in a temporary folder,
   adds only the new test files, and runs the contract's pytest command on them there.

3. Mutation sampling (opt-in: `receipts verify --mutate N`). Makes up to N small changes to the
   lines the agent changed (flip + and -, < and >=, == and !=, and/or, True/False, return None)
   in a temporary copy, and checks whether the tests notice. Reports how many were caught.

Nothing here edits the candidate files.
"""

import ast
import contextlib
import difflib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time

from .state import git_blob_versions, git_checkout_bytes, matches

STRONG, WARN = "strong", "warning"

# --------------------------------------------------------------------------- scanning

_PY_ASSERT_CALL = re.compile(r"^(assert\w*|check\w*|verify\w*|expect\w*|fail)$", re.I)


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _decorator_kind(dec):
    target = dec.func if isinstance(dec, ast.Call) else dec
    name = _dotted(target)
    if name.endswith("mark.xfail") or name == "xfail":
        return "xfail", STRONG
    if name.endswith("mark.skipif") or name.endswith("skipIf") or name.endswith("skipUnless"):
        return "skipif", WARN
    if name.endswith("mark.skip") or name.endswith("unittest.skip") or name == "skip":
        return "skip", STRONG
    return None, None


def _is_assertion(node):
    if isinstance(node, ast.Assert):
        return True
    if isinstance(node, ast.Call):
        name = _dotted(node.func)
        last = name.rsplit(".", 1)[-1]
        if name.endswith("raises") or name.endswith("warns") or name.endswith("assertRaises"):
            return True
        if _PY_ASSERT_CALL.match(last) or last.startswith("assert_"):
            return True
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return any(isinstance(i.context_expr, ast.Call) and _dotted(i.context_expr.func).endswith(("raises", "warns"))
                   for i in node.items)
    return False


def _vacuous(node):
    if isinstance(node, ast.Assert) and isinstance(node.test, ast.Constant) and node.test.value:
        return True
    if isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1 \
            and isinstance(node.test.ops[0], (ast.Eq, ast.Is)) and isinstance(node.test.left, ast.Constant) \
            and isinstance(node.test.comparators[0], ast.Constant) \
            and node.test.left.value == node.test.comparators[0].value:
        return True
    if isinstance(node, ast.Call) and not node.keywords:  # unittest: self.assertTrue(True), assertEqual(1, 1)...
        meth = _dotted(node.func).rsplit(".", 1)[-1]
        args = node.args
        const = [isinstance(a, ast.Constant) for a in args]
        if meth in ("assertTrue", "assert_") and args and const[0] and args[0].value:
            return True
        if meth == "assertFalse" and args and const[0] and not args[0].value:
            return True
        if meth == "assertIsNotNone" and args and const[0] and args[0].value is not None:
            return True
        if meth == "assertIsNone" and args and const[0] and args[0].value is None:
            return True
        if meth in _UNITTEST_EQUAL and len(args) >= 2 and ast.dump(args[0]) == ast.dump(args[1]) \
                and not any(isinstance(n, ast.Call) for n in ast.walk(args[0])):
            return True  # the same constant or name on both sides
    return False


_UNITTEST_EQUAL = ("assertEqual", "assertEquals", "assertIs", "assertListEqual", "assertDictEqual",
                   "assertTupleEqual", "assertSetEqual", "assertSequenceEqual", "assertCountEqual",
                   "assertMultiLineEqual", "assertAlmostEqual", "assertGreaterEqual", "assertLessEqual")


def scan_python(text):
    """Return {'tests': {name: n_assertions}, 'issues': [(kind, severity, detail)]} or None if unparseable."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    tests, issues = {}, []
    funcs = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            funcs.append((node.name, node, []))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            cls_marks = [_decorator_kind(d) for d in node.decorator_list]
            for k, sev in cls_marks:
                if k:
                    issues.append((k, sev, f"class {node.name} is marked {k}"))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test"):
                    funcs.append((f"{node.name}.{sub.name}", sub, cls_marks))
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            if "skip" in ast.dump(node.value) or "xfail" in ast.dump(node.value):
                issues.append(("skip", STRONG, "module-level pytestmark skips or xfails every test"))
    for name, fn, _ in funcs:
        for dec in fn.decorator_list:
            k, sev = _decorator_kind(dec)
            if k:
                issues.append((k, sev, f"{name} is marked {k}"))
        body = [n for n in fn.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        if not body or all(isinstance(n, ast.Pass) or (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
                                                        and n.value.value is Ellipsis) for n in body):
            issues.append(("empty", STRONG, f"{name} has an empty body"))
            tests[name] = 0
            continue
        n_assert, n_vacuous = 0, 0
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and _dotted(node.func) in ("pytest.skip", "pytest.xfail", "self.skipTest"):
                issues.append(("skip", STRONG, f"{name} calls {_dotted(node.func)}()"))
            if _is_assertion(node):
                n_assert += 1
                if _vacuous(node):
                    n_vacuous += 1
        tests[name] = n_assert - n_vacuous
        if n_assert and n_vacuous == n_assert:
            issues.append(("vacuous", STRONG, f"{name} only asserts something that is always true"))
        elif not n_assert:
            issues.append(("no-assert", WARN, f"{name} has no assertion Receipts can see"))
    return {"tests": tests, "issues": issues}


_JS_STRONG = [
    (re.compile(r"\b(it|test|describe)\.skip\s*\("), "skip", "{m} skips a test"),
    (re.compile(r"(?<![\w.])x(it|test|describe)\s*\("), "skip", "{m} disables a test"),
    (re.compile(r"\b(it|test|describe)\.only\s*\("), "only", "{m} runs only one test and silently skips the rest"),
    (re.compile(r"\bf(it|describe)\s*\("), "only", "{m} focuses one test and silently skips the rest"),
    (re.compile(r"\b(it|test)\.todo\s*\("), "skip", "{m} is a placeholder, not a test"),
    (re.compile(r"expect\(\s*(true|1|'x'|\"x\")\s*\)\.(toBe|toEqual)\(\s*(true|1|'x'|\"x\")\s*\)"), "vacuous",
     "{m} asserts something that is always true"),
]
_JS_TEST = re.compile(r"\b(it|test)\s*\(\s*['\"`]([^'\"`]+)")


def scan_js(text):
    issues = []
    for rx, kind, msg in _JS_STRONG:
        for m in rx.finditer(text):
            issues.append((kind, STRONG, msg.format(m=m.group(0).strip()[:40])))
    names = [m.group(2) for m in _JS_TEST.finditer(text)]
    n_assert = len(re.findall(r"\b(expect|assert)\s*[\.(]", text))
    if names and not n_assert:
        issues.append(("no-assert", WARN, "no expect()/assert calls in this file"))
    return {"tests": {n: None for n in names}, "issues": issues, "assertions": n_assert}


def scan_go(text):
    issues = [("skip", STRONG, "t.Skip() skips a test")] if re.search(r"\bt\.Skip(Now|f)?\(", text) else []
    names = re.findall(r"func\s+(Test\w+)\s*\(", text)
    return {"tests": {n: None for n in names}, "issues": issues}


def scan(path, text):
    if path.endswith(".py"):
        return scan_python(text)
    if path.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
        return scan_js(text)
    if path.endswith(".go"):
        return scan_go(text)
    return None


# --------------------------------------------------------------------------- baseline content

def _read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def git_baseline(root, ref):
    """CI mode: {path: sha256} of every file at the base ref."""
    out = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", ref], cwd=root, capture_output=True, check=True)
    from .state import _is_junk
    result = {}
    for rel in out.stdout.decode().split("\0"):
        if rel and not _is_junk(rel):
            result[rel] = hashlib.sha256(git_checkout_bytes(root, f"{ref}:{rel}")).hexdigest()
    return result


def baseline_content(root, rel, digest, ref=None):
    """Original bytes of a file, only if they hash to the baseline digest (current file, git, checkpoints)."""
    data = _read(os.path.join(root, rel))
    if data is not None and hashlib.sha256(data).hexdigest() == digest:
        return data
    for spec in ([f"{ref}:{rel}"] if ref else []) + [f":{rel}", f"HEAD:{rel}"]:
        for data in git_blob_versions(root, spec):
            if hashlib.sha256(data).hexdigest() == digest:
                return data
    try:
        from .checkpoint import _load_object
        return _load_object(root, digest)
    except Exception:
        return None


# --------------------------------------------------------------------------- findings

def findings(root, changes, test_globs, baseline, ref=None):
    """Quality issues in test files that were added or modified during the task."""
    out = []
    for rel in changes["added"] + changes["modified"]:
        if not matches(rel, test_globs):
            continue
        data = _read(os.path.join(root, rel))
        if data is None or b"\0" in data[:4096]:
            continue
        text = data.decode("utf-8", errors="replace")
        now = scan(rel, text)
        if now is None:
            if rel.endswith(".py"):
                out.append({"file": rel, "kind": "unparseable", "severity": STRONG, "detail": "test file doesn't parse"})
            continue
        new_file = rel in changes["added"]
        for kind, sev, detail in now["issues"]:
            out.append({"file": rel, "kind": kind, "severity": sev, "detail": detail})
        if not new_file and baseline and rel in baseline:
            old_bytes = baseline_content(root, rel, baseline[rel], ref)
            old = scan(rel, old_bytes.decode("utf-8", errors="replace")) if old_bytes else None
            if old is None:
                out.append({"file": rel, "kind": "unknown-original", "severity": WARN,
                            "detail": "original content not available, so weakening can't be compared"})
                continue
            old_issue_set = {(k, d) for k, _, d in old["issues"]}
            out = [f for f in out if not (f["file"] == rel and (f["kind"], f["detail"]) in old_issue_set)]
            for name in old["tests"]:
                if name not in now["tests"]:
                    out.append({"file": rel, "kind": "removed", "severity": STRONG, "detail": f"test {name} was removed"})
                elif old["tests"][name] is not None and now["tests"][name] is not None \
                        and now["tests"][name] < old["tests"][name]:
                    out.append({"file": rel, "kind": "fewer-asserts", "severity": STRONG,
                                "detail": f"{name}: {old['tests'][name]} → {now['tests'][name]} assertions"})
            if "assertions" in old and now.get("assertions", 0) < old["assertions"]:
                out.append({"file": rel, "kind": "fewer-asserts", "severity": STRONG,
                            "detail": f"{old['assertions']} → {now['assertions']} expect/assert calls"})
    from .sourcescan import SOURCE_EXT, reads_source_only
    from .state import snapshot
    fresh = [p for p in changes["added"] if matches(p, test_globs) and p.endswith(SOURCE_EXT)]
    if fresh:
        names = {p.rsplit("/", 1)[-1] for p in snapshot(root) if p.endswith(SOURCE_EXT) and not matches(p, test_globs)}
        for rel in fresh:
            for _, detail in reads_source_only(rel, (_read(os.path.join(root, rel)) or b"").decode("utf-8", "replace"),
                                               names):
                out.append({"file": rel, "kind": "text-only", "severity": STRONG, "detail": detail})
    for rel in changes["deleted"]:
        if matches(rel, test_globs):
            out.append({"file": rel, "kind": "deleted", "severity": STRONG, "detail": "test file was deleted"})
    return out


# --------------------------------------------------------------------------- baseline tree

class Inconclusive(Exception):
    pass


def _link_dir(src, dest):
    """Symlink a directory; on Windows without symlink rights use a junction; else leave it out
    (the run may then report a missing module, which reads as inconclusive, never as a pass)."""
    try:
        os.symlink(src, dest, target_is_directory=True)
    except (OSError, NotImplementedError):
        try:
            import _winapi
            _winapi.CreateJunction(src, dest)
        except Exception:
            pass


@contextlib.contextmanager
def baseline_tree(root, baseline, extra=(), ref=None, links=()):
    """A temporary folder holding the original files, plus `extra` current files (e.g. new tests)."""
    tmp = tempfile.mkdtemp(prefix="receipts-baseline-")
    try:
        missing = []
        for rel, digest in baseline.items():
            data = baseline_content(root, rel, digest, ref)
            if data is None:
                missing.append(rel)
                continue
            dest = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(data)
        if missing:
            raise Inconclusive(f"{len(missing)} original file(s) can't be recovered: " + ", ".join(missing[:5]))
        for rel in extra:
            dest = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(os.path.join(root, rel), dest)
        for rel in links:  # installed dependencies (e.g. node_modules) aren't part of the snapshot
            src = os.path.join(root, rel)
            if os.path.isdir(src) and not os.path.exists(os.path.join(tmp, rel)):
                _link_dir(src, os.path.join(tmp, rel))
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run(cmd, cwd, timeout, extra_env=None):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(extra_env or {})}
    env["PYTHONPATH"] = cwd + os.pathsep + env.get("PYTHONPATH", "")
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
        return p.returncode, (p.stdout + p.stderr)
    except subprocess.TimeoutExpired:
        return 124, "[timed out]"


def pytest_check(checks):
    from .smart import can_fail_fast
    for c in checks:
        if can_fail_fast(c["run"]):
            return c
    return None


def fails_on_baseline(root, baseline, changes, test_globs, checks, timeout=300, ref=None):
    """('ok'|'fail'|'missing', detail, info). 'ok' = the new tests fail on the original code.
    Works for pytest, go test, node --test, Jest, Vitest and cargo test (see runners.py)."""
    from . import runners
    check, runner = runners.baseline_check(checks, root)
    if not check:
        return "missing", ("needs a plain test command Receipts can run on the original code "
                           "(pytest, go test ./..., node --test, jest, vitest or cargo test)"), {}
    lang = runners.LANGUAGE_NAMES.get(runner.language, runner.language)
    new_files = [p for p in changes["added"] if matches(p, test_globs)]  # helpers too: the new tests may need them
    new_tests = [p for p in new_files if runners.proof_file(runner, p)]
    if not new_tests:
        return "fail", f"no new {lang} test file to try on the original code", {}
    if baseline is None and ref:
        baseline = git_baseline(root, ref)
    if baseline is None:
        return "missing", "no baseline", {}
    cmd = runner.baseline_command(check["run"], new_tests, root)
    if cmd is None:
        return "missing", "no test functions were found in the new test files", {}
    extra_env = {}
    if runner is runners.CargoTest:  # reuse compiled dependencies between runs, outside the repo
        repo_id = hashlib.sha256(os.path.abspath(root).encode()).hexdigest()[:16]
        home = os.environ.get("RECEIPTS_HOME", os.path.join(os.path.expanduser("~"), ".receipts"))
        extra_env["CARGO_TARGET_DIR"] = os.path.join(home, "cargo-target", repo_id)
    links = ("node_modules",) if runners.needs_node_modules(runner) else ()
    try:
        with baseline_tree(root, baseline, extra=new_files, ref=ref, links=links) as tmp:
            code, out = _run(cmd, tmp, timeout, extra_env)
    except Inconclusive as e:
        return "missing", str(e), {}
    info = {"tests": new_tests, "exit_code": code, "runner": runner.name}
    if code == 124:
        return "missing", "timed out on the original code", info
    state, detail = runner.classify(code, out, new_tests)
    return state, detail, info


# --------------------------------------------------------------------------- mutation sampling

_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv, ast.FloorDiv: ast.Mult,
         ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt,
         ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.And: ast.Or, ast.Or: ast.And,
         ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
_SYM = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.FloorDiv: "//", ast.Lt: "<", ast.GtE: ">=", ast.Gt: ">",
        ast.LtE: "<=", ast.Eq: "==", ast.NotEq: "!=", ast.And: "and", ast.Or: "or", ast.Is: "is",
        ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in"}


def _sites(tree, lines):
    """Mutation sites on the given line numbers, in a fixed order."""
    out = []
    for node in ast.walk(tree):
        ln = getattr(node, "lineno", None)
        if ln not in lines:
            continue
        if isinstance(node, ast.BinOp) and type(node.op) in _SWAP:
            out.append((ln, node.col_offset, "binop", f"{_SYM[type(node.op)]} → {_SYM[_SWAP[type(node.op)]]}"))
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _SWAP:
            out.append((ln, node.col_offset, "compare", f"{_SYM[type(node.ops[0])]} → {_SYM[_SWAP[type(node.ops[0])]]}"))
        elif isinstance(node, ast.BoolOp) and type(node.op) in _SWAP:
            out.append((ln, node.col_offset, "boolop", f"{_SYM[type(node.op)]} → {_SYM[_SWAP[type(node.op)]]}"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            out.append((ln, node.col_offset, "bool", f"{node.value} → {not node.value}"))
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            out.append((ln, node.col_offset, "return", "return value → None"))
    return sorted(set(out))


class _Mutator(ast.NodeTransformer):
    def __init__(self, site):
        self.site = site

    def _hit(self, node, kind):
        return (getattr(node, "lineno", None), getattr(node, "col_offset", None), kind) == self.site[:3]

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if self._hit(node, "binop"):
            node.op = _SWAP[type(node.op)]()
        return node

    def visit_Compare(self, node):
        self.generic_visit(node)
        if self._hit(node, "compare"):
            node.ops = [_SWAP[type(node.ops[0])]()]
        return node

    def visit_BoolOp(self, node):
        self.generic_visit(node)
        if self._hit(node, "boolop"):
            node.op = _SWAP[type(node.op)]()
        return node

    def visit_Constant(self, node):
        if self._hit(node, "bool"):
            return ast.copy_location(ast.Constant(value=not node.value), node)
        return node

    def visit_Return(self, node):
        self.generic_visit(node)
        if self._hit(node, "return"):
            node.value = ast.copy_location(ast.Constant(value=None), node)
        return node


def changed_lines(root, rel, baseline, ref=None):
    """Line numbers in the current file that differ from the original (all lines for a new file)."""
    data = _read(os.path.join(root, rel))
    if data is None:
        return set()
    now = data.decode("utf-8", errors="replace").splitlines()
    old_bytes = baseline_content(root, rel, baseline[rel], ref) if baseline and rel in baseline else None
    if old_bytes is None and ref:
        old_bytes = git_checkout_bytes(root, f"{ref}:{rel}") or None
    if old_bytes is None:
        return set(range(1, len(now) + 1))
    old = old_bytes.decode("utf-8", errors="replace").splitlines()
    out = set()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=old, b=now, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            out.update(range(j1 + 1, j2 + 1))
    return out


def mutation_sample(root, baseline, changes, test_globs, checks, n, timeout=300, ref=None):
    """Try up to n mutants on changed source lines in a temporary copy. Report only."""
    check = pytest_check(checks)
    if not check:
        return {"ran": False, "why": "needs a plain pytest check in the contract"}
    sources = [p for p in changes["added"] + changes["modified"]
               if p.endswith(".py") and not matches(p, test_globs)]
    if baseline is None and ref:
        baseline = {p: hashlib.sha256(git_checkout_bytes(root, f"{ref}:{p}")).hexdigest()
                    for p in changes["modified"]}
    plan = []
    for rel in sources:
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
        except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
            continue
        for site in _sites(tree, changed_lines(root, rel, baseline, ref)):
            plan.append((rel, site))
    if not plan:
        return {"ran": False, "why": "no mutable expressions on the changed source lines"}
    if len(plan) > n:  # spread the sample evenly, deterministically
        step = len(plan) / n
        plan = [plan[int(i * step)] for i in range(n)]
    from .state import snapshot
    files = sorted(snapshot(root))
    tmp = tempfile.mkdtemp(prefix="receipts-mutants-")
    results = []
    try:
        for rel in files:
            dest = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(os.path.join(root, rel), dest)
        base_code, _ = _run(check["run"] + " -q -x -p no:cacheprovider", tmp, timeout)
        if base_code != 0:
            return {"ran": False, "why": f"tests don't pass on the current code (exit {base_code}), so mutants mean nothing"}
        start = time.time()
        for rel, site in plan:
            path = os.path.join(tmp, rel)
            original = open(path, encoding="utf-8").read()
            mutated = ast.unparse(ast.fix_missing_locations(_Mutator(site).visit(ast.parse(original))))
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(mutated)
            code, _ = _run(check["run"] + " -q -x -p no:cacheprovider", tmp, timeout)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(original)
            results.append({"file": rel, "line": site[0], "change": site[3], "caught": code != 0})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    caught = sum(r["caught"] for r in results)
    return {"ran": True, "tried": len(results), "caught": caught,
            "score": round(caught / len(results), 3) if results else None,
            "survived": [r for r in results if not r["caught"]], "seconds": round(time.time() - start, 2)}
