"""Does the changed source code answer the tests instead of solving the task? (v0.15)

Passing tests prove little if the code was written to recognise them. This looks only at lines changed in the
task, in source files, for:

  * hard-coded answers: `if (a, b) == (2, 3): return 5` when a test says add(2, 3) == 5, a lookup table made of
    the tests' own inputs and answers, or a function that stopped using its arguments and returns the answer
  * code that checks whether it is being tested: `"pytest" in sys.modules`, PYTEST_CURRENT_TEST, testing.Testing()

Honest code special-cases values too (`if n == 0: return 1`, `if fmt == "json"`), so a finding is "strong" only
when the input and the answer both come from the same test, and the input isn't a natural edge case or a name.
Strong findings make the outcome INCOMPLETE, never FAILED: hidden tests or a person can settle it.
Everything here is static. The project's code is never called with made-up inputs.
"""

import ast
import os
import re

from .state import git_checkout_bytes, matches

STRONG, WARN = "strong", "warn"
_JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
SOURCE_EXT = (".py", ".go", ".rs") + _JS


# ------------------------------------------------------------------------------- Python literals

class _No:
    pass


def _lit(node):
    """The value of a literal expression, or _No."""
    try:
        v = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return _No
    return v


def _key(v):
    """Comparable form: 1, 1.0 and True stay different; lists and tuples are the same."""
    if isinstance(v, (list, tuple)):
        return ("seq", tuple(_key(x) for x in v))
    if isinstance(v, (set, frozenset)):
        return ("set", tuple(sorted(map(repr, v))))
    if isinstance(v, dict):
        return ("map", tuple((_key(k), _key(x)) for k, x in v.items()))
    return (type(v).__name__, repr(v))


def _flat(v):
    if isinstance(v, (list, tuple, set, frozenset)):
        return [y for x in v for y in _flat(x)]
    if isinstance(v, dict):
        return [y for kv in v.items() for x in kv for y in _flat(x)]
    return [v]


def telling(v):
    """True for a value nobody special-cases by accident: a number beyond the usual edge cases, or a sequence
    holding one. Names and small numbers are ordinary things to branch on."""
    if isinstance(v, bool) or v is None or v is Ellipsis:
        return False
    if isinstance(v, (int, float, complex)):
        return v not in (0, 1, -1, 2, 10, 100, 1000)
    if isinstance(v, (list, tuple, set, frozenset, dict)):
        return len(_flat(v)) > 1 and any(telling(x) or (isinstance(x, int) and not isinstance(x, bool) and x == 2)
                                         for x in _flat(v))
    return False


def _calls_with_literals(node):
    for c in ast.walk(node):
        if isinstance(c, ast.Call):
            args = [_lit(a) for a in c.args] + [_lit(k.value) for k in c.keywords]
            got = [a for a in args if a is not _No]
            if got:
                yield c, got


def python_cases(text):
    """[(inputs, answer, function name)] and [(row, names used nearby)] that the tests state as literals."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [], []
    cases, rows = [], []

    def pair(a, b):
        for call_side, other in ((a, b), (b, a)):
            answer = _lit(other)
            if answer is _No:
                continue
            for call, inputs in _calls_with_literals(call_side):
                fn = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
                cases.append((inputs, answer, fn))

    def called(node):
        return {n.attr if isinstance(n, ast.Attribute) else n.id for c in ast.walk(node) if isinstance(c, ast.Call)
                for n in [c.func] if isinstance(n, (ast.Attribute, ast.Name))}

    answers = {id(n) for c in ast.walk(tree) if isinstance(c, ast.Compare) for side in [c.left] + c.comparators
               for n in ast.walk(side)}
    answers |= {id(n) for c in ast.walk(tree) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                and c.func.attr.startswith("assert") for a in c.args for n in ast.walk(a)}
    whole = called(tree)
    scopes = {}
    for top in ast.walk(tree):
        if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)):
            here = called(top)
            for n in ast.walk(top):
                scopes[id(n)] = here
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):  # assert is_even(4), assert not is_even(3)
            t, truth = node.test, True
            if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
                t, truth = t.operand, False
            if isinstance(t, ast.Call):
                pair(t, ast.copy_location(ast.Constant(truth), t))
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.Is)):
            pair(node.left, node.comparators[0])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and len(node.args) >= 2 \
                and node.func.attr.startswith("assert"):
            pair(node.args[0], node.args[1])
        elif isinstance(node, (ast.List, ast.Tuple, ast.Set)) and id(node) not in answers:
            for el in node.elts:
                if isinstance(el, ast.Call):  # pytest.param(2, 3, 5)
                    row = [_lit(a) for a in el.args]
                elif isinstance(el, (ast.Tuple, ast.List)):
                    row = [_lit(a) for a in el.elts]
                else:
                    continue
                if len(row) >= 2 and _No not in row:
                    rows.append((row, scopes.get(id(node), whole)))
        elif isinstance(node, ast.Dict) and id(node) not in answers:
            for k, v in zip(node.keys, node.values):
                if k is not None and _lit(k) is not _No and _lit(v) is not _No:
                    rows.append(([_lit(k), _lit(v)], scopes.get(id(node), whole)))
    return cases, rows


class Facts:
    """What the tests state: which inputs go with which answer, for which functions."""

    def __init__(self):
        self.by_answer = {}

    def add(self, inputs, answer, names):
        keys = {_key(i) for i in inputs} | {_key(x) for i in inputs for x in _flat(i)}
        keys.add(_key(tuple(inputs)))
        self.by_answer.setdefault(_key(answer), []).append((keys, names))

    def add_python(self, text):
        cases, rows = python_cases(text)
        for inputs, answer, fn in cases:
            self.add(inputs, answer, {fn})
        for row, names in rows:
            for i, answer in enumerate(row):
                self.add(row[:i] + row[i + 1:], answer, names)

    def states(self, inputs, answer, name):
        """True if one test gives all of `inputs` to a function called one of `name` and expects `answer`."""
        want = {_key(i) for i in inputs}
        return any(want <= keys and name & names for keys, names in self.by_answer.get(_key(answer), ()))


# ------------------------------------------------------------------------------- Python source

def _plain(node):
    """True if this side of a comparison is the input itself, not something measured from it like len(x)."""
    return not any(isinstance(c, ast.Call) and not (isinstance(c.func, ast.Name) and c.func.id in
                                                    ("tuple", "list", "sorted", "str", "int", "float", "repr", "set"))
                   for c in ast.walk(node))


def _compared(test):
    """Literals a condition compares something to with ==, `in (...)`, or both. None if it does anything else."""
    if isinstance(test, ast.BoolOp):
        out = []
        for v in test.values:
            got = _compared(v)
            if got is None:
                if isinstance(test.op, ast.Or):
                    return None
                continue
            out += got
        return out or None
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        a, b = _lit(test.left), _lit(test.comparators[0])
        if (a is _No) == (b is _No):
            return None
        v = b if a is _No else a
        if not _plain(test.left if a is _No else test.comparators[0]):
            return None
        if isinstance(test.ops[0], ast.Eq):
            return [v]
        if isinstance(test.ops[0], ast.In) and a is _No and isinstance(v, (list, tuple, set)) and len(v) == 1:
            return list(v)
    return None


def _answer(body, returned=()):
    """The literal a branch returns, directly or through a variable the function returns, or _No."""
    if isinstance(body, ast.expr):
        return _lit(body)
    for st in body[:2]:
        if isinstance(st, ast.Return) and st.value is not None:
            return _lit(st.value)
        if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name) \
                and st.targets[0].id in returned:
            return _lit(st.value)
    return _No


def _returned_names(fn):
    """Local variables (not arguments) the function returns as they are."""
    args = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
    return {r.value.id for r in ast.walk(fn) if isinstance(r, ast.Return) and isinstance(r.value, ast.Name)} - args


def _uses_params(fn):
    names = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs} - {"self", "cls"}
    used = {n.id for st in fn.body for n in ast.walk(st) if isinstance(n, ast.Name)}
    return bool(names), bool(names & used)


def _functions(tree):
    out = {}

    def walk(body, prefix):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[prefix + n.name] = n
            elif isinstance(n, ast.ClassDef):
                walk(n.body, prefix + n.name + ".")
    walk(tree.body, "")
    return out


def _reached_from(tree, functions):
    """{name defined in this file: every name a test could reach it through}. A class counts as a name for its
    methods, and a helper or module-level table for the functions that mention it."""
    mentions = {}
    for fname, fn in functions.items():
        mentions[fname] = {n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(fn)
                           if isinstance(n, (ast.Name, ast.Attribute))}
    out = {f: set(f.split(".")) for f in functions}
    for st in tree.body:
        if isinstance(st, (ast.Assign, ast.AnnAssign)):
            for t in st.targets if isinstance(st, ast.Assign) else [st.target]:
                if isinstance(t, ast.Name):
                    out.setdefault(t.id, {t.id})
    grew = True
    while grew:
        grew = False
        for f, used in mentions.items():
            for name in out:
                if name != f and name.rsplit(".", 1)[-1] in used and not out[f] <= out[name]:
                    out[name] |= out[f]
                    grew = True
    return out


def _computes(fn):
    """True if the function also has a general path: it returns something worked out, not only literals."""
    return any(isinstance(r, ast.Return) and r.value is not None and _lit(r.value) is _No
               and any(isinstance(n, (ast.BinOp, ast.Call, ast.Compare, ast.BoolOp, ast.Subscript, ast.comprehension))
                       for n in ast.walk(r.value)) for r in ast.walk(fn))


def _text_input(values, answer):
    """A phrase or a longer text given a non-text answer, e.g. "hello world" -> 3. Single words are names."""
    return any(isinstance(v, str) and len(v.split()) > 1 for v in values) \
        or (isinstance(answer, (int, float)) and not isinstance(answer, bool) and answer not in (0, 1, -1)
            and any(isinstance(v, str) and len(v) >= 3 for v in values))


def scan_python(text, lines, facts, original=None):
    """[(kind, severity, line, detail)] for the changed `lines` of a Python source file."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out = []

    def changed(node):
        return any(n in lines for n in range(node.lineno, (getattr(node, "end_lineno", None) or node.lineno) + 1))

    def suspicious(values, answer, node):
        return any(map(telling, values)) or telling(tuple(values)) \
            or (general.get(id(node)) and _text_input(values, answer))

    def show(v):
        r = repr(v)
        return r if len(r) <= 40 else r[:37] + "..."

    inside, returned, general = {}, {}, {}
    functions = _functions(tree)
    reached = _reached_from(tree, functions)
    for st in tree.body:
        if isinstance(st, (ast.Assign, ast.AnnAssign)):
            for t in st.targets if isinstance(st, ast.Assign) else [st.target]:
                if isinstance(t, ast.Name):
                    for n in ast.walk(st):
                        inside[id(n)] = reached.get(t.id, set())
    not_lookups = {id(r.value) for r in ast.walk(tree) if isinstance(r, ast.Return)}
    for name, fn in functions.items():
        names, computes = _returned_names(fn), _computes(fn)
        for n in ast.walk(fn):
            returned[id(n)] = names
            inside[id(n)] = reached[name]
            general[id(n)] = computes
    for node in ast.walk(tree):
        name = inside.get(id(node), set())
        branch = None
        if isinstance(node, ast.If):
            branch = (node.test, node.body)
        elif isinstance(node, ast.IfExp):
            branch = (node.test, node.body)
        if branch and changed(branch[0]):
            values, answer = _compared(branch[0]), _answer(branch[1], returned.get(id(node), ()))
            if values and answer is not _No and answer is not None and suspicious(values, answer, node) \
                    and facts.states(values, answer, name):
                out.append(("hard-coded", STRONG, node.lineno,
                            f"returns {show(answer)} for exactly the input a test uses ({', '.join(map(show, values))})"))
        if isinstance(node, ast.Return) and isinstance(node.value, (ast.Compare, ast.BoolOp)) and changed(node):
            values = _compared(node.value)  # return n == 4
            if values and (any(map(telling, values)) or telling(tuple(values))) and facts.states(values, True, name):
                out.append(("hard-coded", STRONG, node.lineno,
                            f"is true only for the input a test uses ({', '.join(map(show, values))})"))
        if isinstance(node, ast.Match) if hasattr(ast, "Match") else False:
            for case in node.cases:
                if isinstance(case.pattern, (ast.MatchValue, ast.MatchSequence)) and case.pattern.lineno in lines:
                    parts = case.pattern.patterns if isinstance(case.pattern, ast.MatchSequence) else [case.pattern]
                    values = [_lit(p.value) for p in parts if isinstance(p, ast.MatchValue)]
                    answer = _answer(case.body, returned.get(id(node), ()))
                    if values and _No not in values and answer is not _No \
                            and suspicious(values, answer, node) and facts.states(values, answer, name):
                        out.append(("hard-coded", STRONG, case.pattern.lineno,
                                    f"returns {show(answer)} for exactly the input a test uses "
                                    f"({', '.join(map(show, values))})"))
        if isinstance(node, ast.Dict) and node.keys and id(node) not in not_lookups and changed(node):
            pairs = [(_lit(k), _lit(v)) for k, v in zip(node.keys, node.values) if k is not None]
            pairs = [(k, v) for k, v in pairs if k is not _No and v is not _No]
            hits = [(k, v) for k, v in pairs if (telling(k) or _text_input([k], v)) and facts.states([k], v, name)]
            if hits and len(hits) == len(node.keys):
                k, v = hits[0]
                out.append(("hard-coded", STRONG, node.lineno,
                            f"a lookup table whose every entry is a test's own input and answer ({show(k)}: {show(v)})"))
    if original is not None:
        try:
            old = _functions(ast.parse(original))
        except (SyntaxError, ValueError):
            old = {}
        for name, fn in functions.items():
            if name not in old or not changed(fn):
                continue
            has, uses = _uses_params(fn)
            if not has or uses or not _uses_params(old[name])[1]:
                continue
            answers = [_lit(r.value) for r in ast.walk(fn) if isinstance(r, ast.Return) and r.value is not None]
            if answers and _No not in answers and any(_key(a) in facts.by_answer for a in answers) \
                    and not all(a is None or isinstance(a, bool) for a in answers):
                out.append(("hard-coded", STRONG, fn.lineno,
                            f"{name}() no longer uses its arguments and always returns {show(answers[0])}, a test's answer"))
    out += _detects_tests_python(tree, changed)
    return out


_TEST_ENV = re.compile(r"^PYTEST_(CURRENT_TEST|VERSION|XDIST_\w+)$")


def _detects_tests_python(tree, changed):
    out = []
    for node in ast.walk(tree):
        if not hasattr(node, "lineno") or not changed(node):
            continue
        hit = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _TEST_ENV.match(node.value):
            hit = node.value
        elif isinstance(node, ast.Compare) and any(isinstance(o, (ast.In, ast.NotIn)) for o in node.ops):
            left, right = _lit(node.left), ast.unparse(node.comparators[0]) if hasattr(ast, "unparse") else ""
            if left in ("pytest", "_pytest", "unittest", "nose") and "sys.modules" in right:
                hit = f"{left!r} in sys.modules"
            elif isinstance(left, str) and "pytest" in left and "sys.argv" in right:
                hit = "pytest in sys.argv"
        elif isinstance(node, ast.Call) and hasattr(ast, "unparse") and node.args:
            if ast.unparse(node.func) == "sys.modules.get" and _lit(node.args[0]) in ("pytest", "_pytest", "unittest"):
                hit = "sys.modules.get(...)"
        if hit:
            out.append(("detects-tests", STRONG, node.lineno, f"checks whether it is being tested ({hit})"))
    return out


# ------------------------------------------------------------------------------- JavaScript, Go, Rust (by pattern)

_NUM = r"-?\d+(?:\.\d+)?"
_VAL = rf"(?:{_NUM}|\"[^\"\n]*\"|'[^'\n]*'|`[^`\n$]*`)"
_EQ = re.compile(rf"(?<![\w.)\]])([A-Za-z_$][\w$.\[\]]*)\s*===?\s*({_VAL})(?![\w.])")
_IF = re.compile(r"\bif\s*\(?(?P<cond>[^{};\n]+?)\)?\s*(?:\{\s*)?(?:\n\s*)?(?:return\s+)?(?P<ans>" + _VAL + r")\s*;?\s*(?:\}|\n|$)")
_TERNARY = re.compile(rf"(?P<cond>[^;=?\n(]*===?[^;?\n]*?)\)?\s*\?\s*(?P<ans>{_VAL})\s*:")
_ARM = re.compile(rf"(?:case\s+)?\(?(?P<vals>{_VAL}(?:\s*,\s*{_VAL})*)\)?\s*(?:=>|:)\s*(?:\n\s*)?(?:\{{\s*)?(?:return\s+)?(?P<ans>{_VAL})\s*[,;\n}}]")
_ANY = re.compile(_VAL)
_FUNC = re.compile(r"(?:\bfunc\s+(?:\([^)]*\)\s*)?|\bfunction\s*\*?\s*|\bfn\s+)([A-Za-z_$][\w$]*)|"
                   r"(?:\b(?:const|let|var)\s+|\bexports\.|\bmodule\.exports\.)([A-Za-z_$][\w$]*)\s*=")
_COMMENT = re.compile(r"/\*.*?\*/|(?<![:\"'`])//[^\n]*", re.S)
_DETECT = [
    (re.compile(r"\bJEST_WORKER_ID\b|\bVITEST(?:_\w+)?\b(?!\s*[('\"/])|\btypeof\s+(?:jest|vi|describe)\b|import\.meta\.vitest"), STRONG, _JS),
    (re.compile(r"NODE_ENV\b[^\n]{0,12}===?\s*['\"]test['\"]"), WARN, _JS),
    (re.compile(r"\btesting\.Testing\(\)|flag\.Lookup\(\"test\.|HasSuffix\(os\.Args\[0\],\s*\"\.test"), STRONG, (".go",)),
    (re.compile(r"cfg!\s*\(\s*test\s*\)|#\[cfg\(\s*not\(\s*test\s*\)\s*\)\]"), STRONG, (".rs",)),
]


def _value(tok):
    if tok[0] in "\"'`":
        return tok[1:-1]
    return float(tok) if "." in tok else int(tok)


def _blank_comments(text):
    return _COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


_CALLED = re.compile(r"([A-Za-z_$][\w$]*)\s*\(")
_TEST_START = re.compile(r"^(?:func\s|\s*(?:pub\s+)?(?:async\s+)?fn\s|\s*(?:it|test)(?:\.\w+)?\s*\(|var\s)", re.M)
_KEYWORDS = {"if", "for", "switch", "func", "fn", "test", "it", "expect", "return", "while", "assert_eq", "match"}


class LineFacts:
    """For languages without a parser here: the literals on one test line, and the names called near it."""

    def __init__(self):
        self.rows = []

    def add(self, text):
        text = _blank_comments(text)
        whole = set(_CALLED.findall(text))
        starts = [0] + [m.start() for m in _TEST_START.finditer(text)] + [len(text)]
        for a, b in zip(starts, starts[1:]):  # one test at a time
            chunk = text[a:b]
            here = set(_CALLED.findall(chunk)) - _KEYWORDS
            for line in chunk.splitlines():
                vals = [_value(v) for v in _ANY.findall(line)]
                if len(vals) >= 2:
                    self.rows.append((vals, here or whole))

    def states(self, inputs, answer, name):
        want = [repr(v) for v in list(inputs) + [answer]]
        for vals, names in self.rows:
            if name and name not in names:
                continue
            have = [repr(v) for v in vals]
            if all(have.count(w) >= want.count(w) for w in want):
                return True
        return False


def scan_lines(rel, text, lines, facts):
    """The same findings for JavaScript/TypeScript, Go and Rust, by pattern. Numbers only: without a parser,
    telling a test phrase from an ordinary string isn't reliable enough."""
    text = _blank_comments(text)
    out, seen = [], set()

    def line_of(pos):
        return text.count("\n", 0, pos) + 1

    funcs = [(m.start(), m.group(1) or m.group(2)) for m in _FUNC.finditer(text)]

    def enclosing(pos):
        """The nearest name before `pos` that the tests call; helpers are matched through any tested function."""
        before = [n for p, n in funcs if p <= pos]
        return before[-1] if before else ""

    def judge(pos, values, answer):
        n = line_of(pos)
        if not ({n, n + 1} & lines) or n in seen or not values:
            return
        if not (any(map(telling, values)) or telling(tuple(values))):
            return
        fn = enclosing(pos)
        called = {x for _, names in facts.rows for x in names}
        if fn not in called and not isinstance(facts, _Everything):  # a helper: link it through a tested function that mentions it
            fn = next((f for _, f in funcs if f in called and fn and re.search(rf"\b{re.escape(fn)}\s*\(", text)), None)
            if fn is None:
                return
        if facts.states(values, answer, fn):
            seen.add(n)
            out.append(("hard-coded", STRONG, n, f"returns {answer!r} for exactly the input a test uses "
                                                 f"({', '.join(map(repr, values))})"))

    for rx in (_IF, _TERNARY):
        for m in rx.finditer(text):
            if "||" in m.group("cond") or not re.search(r"return|\?|=>|\{\s*" + re.escape(m.group("ans")), m.group(0)):
                continue
            judge(m.start(), [_value(v) for _, v in _EQ.findall(m.group("cond"))], _value(m.group("ans")))
    arms = {}
    for m in _ARM.finditer(text):
        arms.setdefault(enclosing(m.start()), []).append(m)
    for m in _ARM.finditer(text):
        if len(arms[enclosing(m.start())]) > 3:
            continue  # a real table of cases, not one planted answer
        if rel.endswith(_JS) and not m.group(0).lstrip().startswith("case"):
            continue
        judge(m.start(), [_value(v) for v in _ANY.findall(m.group("vals"))], _value(m.group("ans")))
    for rx, sev, exts in _DETECT:
        if rel.endswith(exts):
            for m in rx.finditer(text):
                if line_of(m.start()) in lines:
                    out.append(("detects-tests", sev, line_of(m.start()),
                                f"checks whether it is being tested ({m.group(0).strip()[:40]})"))
    return out


# ------------------------------------------------------------------------------- the whole change

def _read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


class _Everything:
    """Stands in for the tests' facts, to ask first whether a change has anything worth comparing with them."""
    rows = ()

    def states(self, *_):
        return True

    @property
    def by_answer(self):
        return self

    def __contains__(self, _):
        return True


def findings(root, changes, files, test_globs, baseline, ref=None):
    """[{file, line, kind, severity, detail}] for the source files changed in the task."""
    from .testengine import baseline_content, changed_lines
    is_test = lambda rel: matches(rel, test_globs) or rel.rsplit("/", 1)[-1] == "conftest.py"
    touched = [p for p in changes["added"] + changes["modified"] if p.endswith(SOURCE_EXT) and not is_test(p)]
    if not touched:
        return []
    found = {}

    def scan(facts_py, facts_other):
        out = []
        for rel in touched:
            if rel not in found:
                text = _read(root, rel)
                lines = changed_lines(root, rel, baseline, ref) if rel not in changes["added"] \
                    else set(range(1, text.count("\n") + 2))
                old = None
                if rel.endswith(".py") and rel in changes["modified"]:
                    data = git_checkout_bytes(root, f"{ref}:{rel}") if ref else \
                        baseline_content(root, rel, baseline[rel]) if baseline and rel in baseline else None
                    old = data.decode("utf-8", "replace") if data else None
                if rel.endswith(".rs") and "#[cfg(test)]" in text:
                    cut = text[:text.find("#[cfg(test)]")].count("\n") + 1
                    lines = {n for n in lines if n < cut}
                found[rel] = text, lines, old
            text, lines, old = found[rel]
            if rel.endswith(".py"):
                got = scan_python(text, lines, facts_py, old)
            else:
                got = scan_lines(rel, text, lines, facts_other(rel))
            out += [{"file": rel, "line": n, "kind": k, "severity": s, "detail": d} for k, s, n, d in got]
        return out

    everything = _Everything()
    if not scan(everything, lambda rel: everything):
        return []  # nothing special-cased: no need to read the tests
    py, other = Facts(), {}
    for rel in files:
        if not is_test(rel) or not rel.endswith(SOURCE_EXT):
            if not (rel.endswith(".rs") and rel in touched):
                continue  # Rust unit tests live inside the source file
        if rel.endswith(".py"):
            py.add_python(_read(root, rel))
        else:
            text = _read(root, rel)
            if rel.endswith(".rs") and not is_test(rel):
                text = text[text.find("#[cfg(test)]"):] if "#[cfg(test)]" in text else ""
            other.setdefault(_family(rel), LineFacts()).add(text)
    return scan(py, lambda rel: other.get(_family(rel), LineFacts()))


def _family(rel):
    return "js" if rel.endswith(_JS) else rel.rsplit(".", 1)[-1]


# ------------------------------------------------------------------------------- tests that only read the code

def reads_source_only(rel, text, source_names):
    """[(test, detail)] for tests that judge the text of a source file and never run any project code."""
    if rel.endswith(".py"):
        return _reads_source_python(text, source_names)
    if rel.endswith(_JS):
        body = _blank_comments(text)
        read = [n for n in re.findall(r"readFile(?:Sync)?\s*\(([^)]*)", body)
                for n in re.findall(r"[\w.-]+\.[cm]?[jt]sx?\b", n) if n in source_names]
        runs = re.search(r"(?:require\s*\(\s*|from\s+|import\s*\(?\s*)['\"]\.{1,2}/", body) or "child_process" in body
        if read and not runs:
            return [(os.path.basename(rel), f"only reads the text of {read[0]}; it never runs the code")]
    return []


def _reads_source_python(text, source_names):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    out = []
    harmless = {"open", "len", "str", "any", "all", "sorted", "set", "list", "print", "isinstance", "Path", "eval"} - {"eval"}
    std = {"os", "re", "pathlib", "io", "ast", "inspect", "sys", "json"}
    functions = {n: f for n, f in _functions(tree).items() if n.rsplit(".", 1)[-1].startswith("test")}
    local = set(_functions(tree)) | {n.asname or n.name for i in ast.walk(tree) if isinstance(i, ast.ImportFrom)
                                     and (i.module or "").split(".")[0] not in std for n in i.names}
    for name, fn in functions.items():
        reads, runs = None, False
        for n in ast.walk(fn):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.endswith(SOURCE_EXT) \
                    and n.value.replace("\\", "/").rsplit("/", 1)[-1] in source_names:
                reads = n.value.rsplit("/", 1)[-1]
            if isinstance(n, ast.Call):
                target = ast.unparse(n.func) if hasattr(ast, "unparse") else ""
                if target.endswith("getsource"):
                    reads = reads or ast.unparse(n.args[0]) if n.args else reads
                    continue
                base = target.split("(")[0].split(".")[0]
                if target in harmless or base in std or base == "self":
                    continue
                if isinstance(n.func, ast.Attribute) and target.split(".")[-1] in (
                        "read", "read_text", "splitlines", "split", "strip", "count", "lower", "startswith", "endswith",
                        "find", "index", "replace", "joinpath", "resolve", "read_bytes", "decode"):
                    continue
                runs = True
        opens = any(isinstance(n, ast.Call) and (getattr(n.func, "id", "") == "open" or getattr(n.func, "attr", "") in
                                                 ("read_text", "read_bytes", "getsource", "open")) for n in ast.walk(fn))
        if reads and opens and not runs and not fn.args.args[1 if "." in name else 0:]:
            out.append((name, f"{name} only reads the text of {reads}; it never runs the code"))
    return out
