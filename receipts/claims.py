"""Split an agent's final message into claims and match each one to real evidence."""

import re

# Each rule: (kind, regex). Order matters: the first match wins for a sentence.
RULES = [
    ("tests", re.compile(r"\b(all\s+)?(unit\s+|the\s+)?tests?\s+(now\s+|are\s+|all\s+)?(pass|passing|passed|green|succeed|succeeded|work)", re.I)),
    ("tests", re.compile(r"\b(test suite|pytest|jest)\b.*\b(pass|green|succeed)", re.I)),
    ("build", re.compile(r"\b(build|compil\w*)\b.*\b(pass|passes|succeed\w*|works|clean|green|fine)|\bcompiles\b|\bbuilds (cleanly|successfully)", re.I)),
    ("lint", re.compile(r"\blint\w*\b.*\b(pass|clean|green|no (errors|warnings))", re.I)),
    ("deploy", re.compile(r"\b(deployed|is live|went live|pushed to (prod|production|staging)|released)\b", re.I)),
    ("file", re.compile(r"\b(created|added|updated|modified|edited|wrote|changed|implemented in)\s+(?:the\s+)?(?:new\s+)?(?:file\s+)?`?(?P<path>[\w./-]+\.[A-Za-z]{1,6})`?", re.I)),
    ("file", re.compile(r"\b(added|implemented|wrote|updated|changed|fixed|refactored|moved)\b[^.]*?\b(?:in|to|into)\s+`?(?P<path>[\w./-]+\.(?:py|js|jsx|ts|tsx|go|rs|java|kt|rb|php|cs|c|cc|cpp|h|swift|sql|sh|md|json|ya?ml|toml|html|css))`?", re.I)),
    ("done", re.compile(r"\b(fixed|implemented|resolved|completed|finished|done|working now|works now|all set)\b", re.I)),
]

SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def extract(text):
    claims = []
    for raw in SENTENCE_SPLIT.split(text or ""):
        sentence = raw.strip(" -*•\t")
        if len(sentence) < 3:
            continue
        for kind, rx in RULES:
            m = rx.search(sentence)
            if m:
                claim = {"text": sentence[:200], "kind": kind}
                if kind == "file":
                    claim["path"] = m.group("path").strip("`'\"")
                claims.append(claim)
                break
    return claims


def judge(claims, check_results, changes, core_ok, canary=None):
    """Return claims with status: proven | false | no_evidence."""
    by_name = {}
    for r in check_results:
        by_name.setdefault(r["name"].lower(), []).append(r)
    changed = set(changes["added"]) | set(changes["modified"])
    deleted = set(changes["deleted"])

    def named(*words):
        return [r for n, rs in by_name.items() for r in rs if any(w in n for w in words)]

    judged = []
    for c in claims:
        kind = c["kind"]
        status, evidence = "no_evidence", "No check in the contract can prove this."
        if kind in ("tests", "build", "lint"):
            words = {"tests": ("test",), "build": ("build", "compile"), "lint": ("lint",)}[kind]
            rel = named(*words)
            if rel:
                failed = [r for r in rel if not r["passed"]]
                if failed:
                    status = "false"
                    evidence = "; ".join(f"`{r['run']}` exited {r['exit_code']}" for r in failed)
                else:
                    status = "proven"
                    evidence = "; ".join(f"`{r['run']}` passed ({r['seconds']}s)" for r in rel)
        elif kind == "deploy":
            rel = named("deploy", "staging", "prod", "smoke", "health")
            if canary:
                st = canary["state"]
                status = {"VERIFIED": "proven", "FAILED": "false"}.get(st, "no_evidence")
                evidence = {"VERIFIED": f"Canary receipt #{canary['id']}: serving traffic and healthy.",
                            "FAILED": f"Canary receipt #{canary['id']} failed: {canary['reason']}"}.get(
                    st, f"Canary receipt #{canary['id']}: deployed, not yet verified ({canary['reason']})")
            elif rel:
                status = "proven" if all(r["passed"] for r in rel) else "false"
                evidence = "; ".join(f"`{r['run']}` exited {r['exit_code']}" for r in rel)
            else:
                evidence = "No deploy or health check in the contract; nothing confirms it is live."
        elif kind == "file":
            p = c["path"].lstrip("./")
            hit = [f for f in changed if f == p or f.endswith("/" + p)]
            if hit:
                status, evidence = "proven", f"{hit[0]} changed on disk."
            elif any(f == p or f.endswith("/" + p) for f in deleted):
                status, evidence = "false", f"{p} was deleted, not {c['text'].split()[0].lower()}."
            else:
                status, evidence = "false", f"{p} has no change on disk since the baseline."
        elif kind == "done":
            if core_ok:
                status, evidence = "proven", "Every contract check passed and the scope rules held."
            else:
                status, evidence = "false", "The contract's checks or scope rules did not all pass."
        judged.append({**c, "status": status, "evidence": evidence})
    return judged
