"""Definition of Done engine (v0.7).

Turns a task into numbered requirements (REQ-1, REQ-2, ...), each with deterministic evidence
that Receipts can check itself. No model, no network: templates + project detection + keyword
rules. A requirement that can't be checked by machine is marked `manual` and is never reported
as proven.

Evidence types (all deterministic):
  check         a named contract check must have run and passed
  added         at least one new file matches one of `paths`
  changed       at least one added/modified/deleted file matches one of `paths`
  unchanged     no added/modified/deleted file matches any of `paths`
  only_changed  every changed file matches one of `paths` (and at least one changed)
  absent        `pattern` (regex, or the preset "secrets") does not appear in added/modified files
  present       `pattern` appears in at least one candidate file matching `paths`
  manual        a person has to judge it; never counts as proven
  tests_sound   added/modified test files matching `paths` have no skip/xfail/only, vacuous or empty
                tests, and no removed tests or assertions (v0.10)
  fails_on_baseline  the new test files fail on the original code: the regression test reproduces
                the bug (Python/pytest, v0.10)
  mutation_score  at least `min` of the sampled mutants were caught (needs `verify --mutate N`, v0.10)
"""

import os
import re

from .state import matches

EVIDENCE_TYPES = ("check", "added", "changed", "unchanged", "only_changed", "absent", "present", "manual",
                  "tests_sound", "fails_on_baseline", "mutation_score")

DOC_GLOBS = ["README*", "readme*", "docs/**", "doc/**", "CHANGELOG*", "*.md", "*.rst"]

# --------------------------------------------------------------------------- project detection

_LANGS = [
    # language, marker files, test globs, dependency manifests
    ("python", ["pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pytest.ini"],
     ["test_*.py", "*_test.py", "tests/**", "test/**", "conftest.py"],
     ["pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt", "Pipfile", "Pipfile.lock",
      "poetry.lock", "uv.lock"]),
    ("javascript", ["package.json"],
     ["*.test.js", "*.test.ts", "*.test.jsx", "*.test.tsx", "*.spec.js", "*.spec.ts", "__tests__/**",
      "tests/**", "test/**"],
     ["package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb"]),
    ("go", ["go.mod"], ["*_test.go"], ["go.mod", "go.sum"]),
    ("rust", ["Cargo.toml"], ["tests/**"], ["Cargo.toml", "Cargo.lock"]),
    ("java", ["pom.xml", "build.gradle", "build.gradle.kts"], ["src/test/**", "*Test.java", "*Tests.java"],
     ["pom.xml", "build.gradle", "build.gradle.kts", "gradle.lockfile"]),
    ("ruby", ["Gemfile"], ["spec/**", "test/**", "*_spec.rb", "*_test.rb"], ["Gemfile", "Gemfile.lock"]),
]


def detect_project(root):
    """Which languages the repo uses, and the matching test and manifest globs."""
    langs, tests, manifests = [], [], []
    try:
        top = set(os.listdir(root))
    except OSError:
        top = set()
    for name, markers, tglobs, mglobs in _LANGS:
        hit = any(m in top for m in markers)
        if name == "python" and not hit:
            hit = "tests" in top and any(f.endswith(".py") for f in top) or any(
                f.startswith("test_") and f.endswith(".py") for f in top)
        if hit:
            langs.append(name)
            tests += [g for g in tglobs if g not in tests]
            manifests += [g for g in mglobs if g not in manifests]
    if not langs:
        tests = ["test_*", "*_test.*", "*.test.*", "*.spec.*", "tests/**", "test/**", "__tests__/**"]
    return {"languages": langs, "test_globs": tests, "manifest_globs": manifests}


# --------------------------------------------------------------------------- templates

TEMPLATES = ("bugfix", "feature", "refactor", "docs", "dependency", "security", "auth")

# Keyword rules, checked in this order; first match wins. Deterministic on purpose.
_RULES = [
    ("security", r"\b(security|vulnerab\w*|cve-\d+|xss|csrf|sql injection|injection|sanitiz\w*|exploit)\b"),
    ("auth", r"\b(login|log in|logout|sign[- ]?in|sign[- ]?up|auth\w*|password|session|oauth|sso|2fa|mfa)\b"),
    ("dependency", r"\bbump\w*\b|\b(upgrade|downgrade|pin)\s+\S+\s+(to|from)\s+v?\d|"
                   r"\b(update|upgrade)\s+(the\s+|all\s+)?(dependenc\w+|packages?|librar\w+)\b"),
    ("refactor", r"\b(refactor\w*|clean ?up|restructur\w*|reorganiz\w*|rename|extract|simplif\w*|dedup\w*)\b"),
    ("docs", r"\b(docs?|documentation|readme|docstrings?|typos?|changelog|comments?)\b"),
    ("bugfix", r"\b(fix\w*|bug\w*|crash\w*|broken|regression|error|exception|issue #?\d+|wrong|incorrect|fails?)\b"),
    ("feature", r"\b(add|implement\w*|support|introduce|create|build|new|feature|enable|allow)\b"),
]


def classify(task):
    """Pick a template from the task text. Returns (template, matched_word) or (None, None)."""
    text = (task or "").lower()
    for name, rx in _RULES:
        m = re.search(rx, text)
        if m:
            return name, m.group(0)
    return None, None


def _req(text, evidence, required=True):
    return {"text": text, "required": required, "evidence": evidence}


def _tests_pass(check_names):
    if not check_names:
        return _req("The project's checks pass", [{"type": "manual",
                    "note": "no checks were detected; add one with --check"}])
    return _req("All contract checks pass (" + ", ".join(check_names) + ")",
                [{"type": "check", "name": n} for n in check_names])


def template(name, project, check_names, checks=None, root="."):
    """Requirements for a template, before IDs are assigned."""
    tg, mg = project["test_globs"], project["manifest_globs"]
    sound = {"type": "tests_sound", "paths": tg}
    from .runners import baseline_check
    _, runner = baseline_check(checks or [], root)
    can_reproduce = runner is not None and runner.language in project["languages"]
    reproduces = _req("The new test fails on the original code (it really reproduces the bug)",
                      [{"type": "fails_on_baseline", "paths": tg}]) if can_reproduce else None
    tests_pass = _tests_pass(check_names)
    tests_kept = _req("Existing tests are not edited or deleted", [{"type": "protected"}])
    secrets = _req("No secrets or credentials are added to the code", [{"type": "absent", "pattern": "secrets"}])
    if name == "bugfix":
        return [
            _req("A regression test that reproduces the bug is added", [{"type": "added", "paths": tg}, sound]),
            reproduces, tests_pass, tests_kept,
        ]
    if name == "feature":
        return [
            _req("New tests cover the feature", [{"type": "added", "paths": tg}, sound]),
            tests_pass, tests_kept,
            _req("Docs or changelog mention the change", [{"type": "changed", "paths": DOC_GLOBS}], required=False),
        ]
    if name == "refactor":
        return [
            _req("Tests are not added, edited or deleted (behaviour is pinned by the existing suite)",
                 [{"type": "unchanged", "paths": tg}]),
            tests_pass,
            _req("Dependencies are not changed", [{"type": "unchanged", "paths": mg}]) if mg else None,
        ]
    if name == "docs":
        return [
            _req("Only documentation files change", [{"type": "only_changed", "paths": DOC_GLOBS}]),
            tests_pass if check_names else None,
        ]
    if name == "dependency":
        return [
            _req("A dependency manifest or lock file changes",
                 [{"type": "changed", "paths": mg or ["*lock*", "requirements*.txt", "package.json"]}]),
            tests_pass, tests_kept,
        ]
    if name == "security":
        return [
            _req("A test that demonstrates the vulnerability is fixed is added", [{"type": "added", "paths": tg}, sound]),
            reproduces, tests_pass, tests_kept, secrets,
            _req("The fix addresses the root cause, not just the reported input", [{"type": "manual"}]),
        ]
    if name == "auth":
        return [
            _req("Tests cover the new or changed sign-in behaviour", [{"type": "added", "paths": tg}, sound]),
            tests_pass, tests_kept, secrets,
            _req("Passwords are hashed with a slow algorithm, never stored or logged in plain text",
                 [{"type": "manual"}]),
        ]
    raise ValueError(f"unknown template: {name} (choose from {', '.join(TEMPLATES)})")


def build(task, root, check_names, template_name="auto", extra=None, checks=None):
    """Return (requirements, info). `extra` is a list of plain-text manual requirements."""
    project = detect_project(root)
    chosen, why = template_name, None
    if template_name in (None, "auto"):
        chosen, why = classify(task)
    if template_name == "none":
        chosen, base = None, []
    elif chosen:
        base = template(chosen, project, check_names, checks, root)
    else:
        base = [_tests_pass(check_names)]
    reqs = [r for r in base if r]
    for text in extra or []:
        reqs.append(_req(text, [{"type": "manual"}]))
    for i, r in enumerate(reqs, 1):
        r["id"] = f"REQ-{i}"
    reqs = [{"id": r["id"], **{k: v for k, v in r.items() if k != "id"}} for r in reqs]
    notes = []
    if chosen in ("bugfix", "security"):
        from .runners import baseline_check
        if not any(e.get("type") == "fails_on_baseline" for r in reqs for e in r["evidence"]):
            _, runner = baseline_check(checks or [], root)
            if runner is None:
                notes.append("\"the new test fails on the original code\" was not added: it needs a plain test "
                             "command Receipts can run on the original code: a plain pytest check (flags only, no paths "
                             "or -k/-m filters, e.g. `python3 -m pytest -q`), `go test ./...`, `node --test`, jest, "
                             "vitest or `cargo test`")
            else:
                notes.append(f"\"the new test fails on the original code\" was not added: the test command is "
                             f"{runner.name}, but no {runner.language} project was detected")
    return reqs, {"template": chosen, "matched": why, "asked": template_name or "auto", "project": project,
                  "notes": notes}


# --------------------------------------------------------------------------- evaluation

def _changed(changes):
    return changes["added"] + changes["modified"] + changes["deleted"]


def _secret_hits(root, paths):
    from .integrity import _PATTERNS
    hits = []
    for rel in paths:
        text = _read(root, rel)
        if text is None:
            continue
        if any(rx.search(text) for rx, _ in _PATTERNS):
            hits.append(rel)
    return hits


def _read(root, rel, limit=2_000_000):
    try:
        with open(os.path.join(root, rel), "rb") as fh:
            data = fh.read(limit)
    except OSError:
        return None
    if b"\0" in data[:4096]:
        return None  # binary
    return data.decode("utf-8", errors="replace")


def _eval_one(ev, ctx):
    """Return (state, detail). state: 'ok' | 'fail' | 'missing' (no evidence could be produced) | 'manual'."""
    t = ev.get("type")
    ch = ctx["changes"]
    if t == "manual":
        return "manual", ev.get("note") or "a person has to judge this; not machine-checked"
    if t == "check":
        r = ctx["checks"].get(ev.get("name"))
        if r is None:
            return "missing", f"check '{ev.get('name')}' is not in the contract"
        if not r["ran"]:
            return "missing", f"check '{r['name']}' did not run ({r.get('why_not_run')})"
        return ("ok" if r["passed"] else "fail"), f"`{r['run']}` exited {r['exit_code']}"
    if t == "protected":
        hits = ctx["protected_hits"]
        return ("fail", "edited or deleted: " + ", ".join(hits[:5])) if hits else ("ok", "no protected file was touched")
    paths = ev.get("paths") or []
    if t == "added":
        hits = [p for p in ch["added"] if matches(p, paths)]
        return ("ok", "new: " + ", ".join(hits[:5])) if hits else ("fail", "no new file matches " + ", ".join(paths[:6]))
    if t == "changed":
        hits = [p for p in _changed(ch) if matches(p, paths)]
        return ("ok", "changed: " + ", ".join(hits[:5])) if hits else ("fail", "no changed file matches " + ", ".join(paths[:6]))
    if t == "unchanged":
        hits = [p for p in _changed(ch) if matches(p, paths)]
        return ("fail", "changed: " + ", ".join(hits[:5])) if hits else ("ok", "none of " + ", ".join(paths[:6]) + " changed")
    if t == "only_changed":
        allc = _changed(ch)
        other = [p for p in allc if not matches(p, paths)]
        if not allc:
            return "fail", "nothing changed"
        return ("fail", "also changed: " + ", ".join(other[:5])) if other else ("ok", f"{len(allc)} file(s), all in scope")
    if t == "absent":
        files = ch["added"] + ch["modified"]
        if ev.get("pattern") == "secrets":
            hits = _secret_hits(ctx["root"], files)
        else:
            rx = re.compile(ev.get("pattern", "(?!)"))
            hits = [p for p in files if (lambda s: s is not None and rx.search(s))(_read(ctx["root"], p))]
        what = "likely secrets" if ev.get("pattern") == "secrets" else f"/{ev.get('pattern')}/"
        return ("fail", f"{what} found in: " + ", ".join(hits[:5])) if hits else ("ok", f"no {what} in {len(files)} changed file(s)")
    if t == "tests_sound":
        bad = [f for f in ctx.get("test_findings", []) if f["severity"] == "strong" and matches(f["file"], paths or ["**"])]
        warn = [f for f in ctx.get("test_findings", []) if f["severity"] != "strong" and matches(f["file"], paths or ["**"])]
        if bad:
            return "fail", "; ".join(f"{f['file']}: {f['detail']}" for f in bad[:4])
        return "ok", "no skipped, vacuous, empty or weakened tests" + (f" ({len(warn)} warning(s))" if warn else "")
    if t == "fails_on_baseline":
        if "fails_on_baseline" not in ctx["cache"]:
            from .testengine import fails_on_baseline
            ctx["cache"]["fails_on_baseline"] = fails_on_baseline(
                ctx["root"], ctx.get("baseline"), ch, paths, ctx.get("contract_checks", []),
                ctx.get("timeout", 300), ctx.get("ref"))
        state, detail, _ = ctx["cache"]["fails_on_baseline"]
        return state, detail
    if t == "mutation_score":
        m = ctx.get("mutation")
        if not m or not m.get("ran"):
            why = (m or {}).get("why", "run `receipts verify --mutate N` to sample mutants")
            return "missing", f"no mutation sample ({why})"
        need = float(ev.get("min", 0.6))
        return ("ok" if m["score"] >= need else "fail"), f"{m['caught']}/{m['tried']} mutants caught (need {need:.0%})"
    if t == "present":
        rx = re.compile(ev.get("pattern", "(?!)"))
        for rel in ctx["files"]:
            if matches(rel, paths or ["**"]):
                s = _read(ctx["root"], rel)
                if s is not None and rx.search(s):
                    return "ok", f"/{ev.get('pattern')}/ found in {rel}"
        return "fail", f"/{ev.get('pattern')}/ not found"
    return "missing", f"unknown evidence type '{t}'"


def evaluate(requirements, root, changes, check_results, protected_hits, files, extra=None):
    """Judge every requirement. Status per requirement:
       met         all evidence ok
       unmet       some evidence failed
       incomplete  some evidence could not be produced (and none failed)
       manual      only a person can judge it (never counted as proven)"""
    ctx = {"root": root, "changes": changes, "checks": {r["name"]: r for r in check_results},
           "protected_hits": protected_hits, "files": files, "cache": {}, **(extra or {})}
    out = []
    for req in requirements:
        results = []
        for ev in req.get("evidence") or [{"type": "manual", "note": "no evidence defined"}]:
            state, detail = _eval_one(ev, ctx)
            results.append({"type": ev.get("type"), "state": state, "detail": detail})
        states = {r["state"] for r in results}
        if "fail" in states:
            status = "unmet"
        elif "missing" in states:
            status = "incomplete"
        elif states == {"manual"}:
            status = "manual"
        elif "manual" in states:
            status = "manual"
        else:
            status = "met"
        out.append({"id": req.get("id"), "text": req.get("text"), "required": req.get("required", True),
                    "status": status, "evidence": results})
    return out


# --------------------------------------------------------------------------- anti-weakening

def _scope(c):
    s = c.get("scope", {})
    return s.get("allowed", ["**"]), s.get("protected", [])


def weakening(old, new):
    """List the ways `new` asks for less than `old`. Empty list = not weaker."""
    if not old:
        return []
    out = []
    old_checks = {c["name"]: c for c in old.get("checks", [])}
    new_checks = {c["name"]: c for c in new.get("checks", [])}
    for name, c in old_checks.items():
        if name not in new_checks:
            out.append(f"check '{name}' was removed")
        else:
            n = new_checks[name]
            if n.get("run") != c.get("run"):
                out.append(f"check '{name}' command changed: `{c.get('run')}` → `{n.get('run')}`")
            if n.get("expect_exit", 0) != c.get("expect_exit", 0):
                out.append(f"check '{name}' expected exit code changed")
    old_allowed, old_prot = _scope(old)
    new_allowed, new_prot = _scope(new)
    for p in new_allowed:
        if p not in old_allowed:
            out.append(f"scope widened: '{p}' is now allowed")
    for p in old_prot:
        if p not in new_prot:
            out.append(f"protection removed: '{p}'")
    if old.get("require_change", True) and not new.get("require_change", True):
        out.append("'done' no longer requires a file change")
    if new.get("test_config") == "allow" and old.get("test_config") != "allow":
        out.append("changed test settings (pytest.ini, conftest.py, package.json scripts...) are trusted without a re-run")
    if new.get("special_cases") == "allow" and old.get("special_cases") != "allow":
        out.append("answers hard-coded to the tests, and code that detects tests, are no longer held against the work")
    old_reqs = {r["id"]: r for r in old.get("requirements", [])}
    new_reqs = {r["id"]: r for r in new.get("requirements", [])}
    for rid, r in old_reqs.items():
        n = new_reqs.get(rid)
        if n is None:
            out.append(f"{rid} was removed: \"{r.get('text')}\"")
            continue
        if r.get("required", True) and not n.get("required", True):
            out.append(f"{rid} was made optional")
        if n.get("text") != r.get("text"):
            out.append(f"{rid} was reworded: \"{r.get('text')}\" → \"{n.get('text')}\"")
        old_ev = [e for e in r.get("evidence", []) if e.get("type") != "manual"]
        new_ev = [e for e in n.get("evidence", []) if e.get("type") != "manual"]
        for e in old_ev:
            if e not in new_ev:
                out.append(f"{rid} lost evidence: {_ev_label(e)}")
    return out


def _ev_label(e):
    t = e.get("type")
    if t == "check":
        return f"check '{e.get('name')}'"
    if t == "absent" and e.get("pattern") == "secrets":
        return "no secrets in changed files"
    if t in ("absent", "present"):
        return f"{t} /{e.get('pattern')}/"
    if t == "protected":
        return "existing tests untouched"
    if t == "tests_sound":
        return "tests aren't skipped, vacuous or weakened"
    if t == "fails_on_baseline":
        return "fails on the original code"
    if t == "mutation_score":
        return f"catches ≥{float(e.get('min', 0.6)):.0%} of sampled mutants"
    return f"{t} {', '.join(e.get('paths', [])[:4])}"


ICON = {"met": "✅", "unmet": "❌", "incomplete": "⚠️", "manual": "👤"}


def render_requirements(reqs):
    lines = []
    for r in reqs:
        tag = "" if r.get("required", True) else " (advisory)"
        lines.append(f"  {ICON.get(r['status'], '?')} {r['id']}{tag}: {r['text']}")
        for e in r["evidence"]:
            lines.append(f"      {e['detail']}")
    return lines


def describe(reqs):
    """Plain description of requirements for `receipts dod` / `init` output."""
    lines = []
    for r in reqs:
        tag = "" if r.get("required", True) else " (advisory)"
        evs = ", ".join(_ev_label(e) if e["type"] != "manual" else "a person checks" for e in r["evidence"])
        lines.append(f"  {r['id']}{tag}: {r['text']}  [{evs}]")
    return lines
