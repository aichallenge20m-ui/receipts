"""PR Receipts: a one-screen review comment for AI-written pull requests.

What the PR claims vs what Receipts verified, what actually changed, and where a reviewer
should look first.
"""

import re
import subprocess

from .state import _is_junk

MARKER = "<!-- receipts-pr -->"
CODE_EXT = re.compile(r"\.(py|js|jsx|ts|tsx|go|rs|java|kt|rb|php|cs|c|cc|cpp|h|hpp|swift|scala|sql|sh)$", re.I)
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+$|_test\.\w+$|\.(test|spec)\.\w+$", re.I)
RISKS = [
    (re.compile(r"auth|login|passw|secret|token|crypt|permission|acl|session|oauth|jwt|sso", re.I), 3, "security-sensitive"),
    (re.compile(r"payment|billing|invoice|pric|charge|refund|stripe|razorpay|wallet|payout", re.I), 3, "money"),
    (re.compile(r"migration|schema|\.sql$|(^|/)models?(\.py|/)", re.I), 3, "database/schema"),
    (re.compile(r"(^|/)\.github/|dockerfile|docker-compose|\.tf$|terraform|helm|k8s|(^|/)\.env", re.I), 2, "CI/infra/config"),
    (re.compile(r"(^|/)(requirements[^/]*\.txt|package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|"
                r"pyproject\.toml|go\.(mod|sum)|Cargo\.(toml|lock)|Gemfile(\.lock)?)$", re.I), 2, "dependencies"),
]


def numstat(root, base):
    try:
        out = subprocess.run(["git", "diff", "--numstat", "--no-renames", base], cwd=root,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    stats = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and not _is_junk(parts[2]):
            add, rem = (0 if p == "-" else int(p) for p in parts[:2])
            stats[parts[2]] = (add, rem)
    return stats


def assess(receipt, stats):
    ch = receipt["changes"]
    files = sorted(set(ch["added"]) | set(ch["modified"]) | set(ch["deleted"]))
    test_changed = [f for f in files if TEST_PATH.search(f)]
    code_changed = [f for f in files if CODE_EXT.search(f) and not TEST_PATH.search(f)]
    rows = []
    for f in files:
        add, rem = stats.get(f, (0, 0))
        tags, score = [], 0
        for rx, w, label in RISKS:
            if rx.search(f):
                tags.append(label)
                score += w
        if f in ch["deleted"]:
            tags.append("deleted")
            score += 2
        if TEST_PATH.search(f) and f in ch["modified"] + ch["deleted"]:
            tags.append("existing test changed")
            score += 3
        if add + rem > 200:
            tags.append("large change")
            score += 2
        rows.append({"file": f, "add": add, "rem": rem, "tags": tags, "score": score,
                     "status": "added" if f in ch["added"] else "deleted" if f in ch["deleted"] else "modified"})
    rows.sort(key=lambda r: (-r["score"], -(r["add"] + r["rem"]), r["file"]))
    notes = []
    if code_changed and not test_changed:
        notes.append(f"{len(code_changed)} code file(s) changed with no test added or updated.")
    return rows, notes


ICON = {"proven": "✅", "false": "❌", "no_evidence": "⚠️"}
HEAD = {
    "DONE": "✅ Verified: every claim is backed by evidence",
    "DONE_WITH_UNPROVEN_CLAIMS": "✅ Checks pass · ⚠️ some claims have no evidence",
    "UNPROVEN": "⚠️ Unproven claims (strict mode)",
    "NOT_DONE": "❌ Not verified: the PR's claims don't hold up",
    "TAMPERED": "🚫 Contract tampering detected",
}


def _cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def render(receipt, stats):
    rows, notes = assess(receipt, stats)
    total_add = sum(r["add"] for r in rows)
    total_rem = sum(r["rem"] for r in rows)
    out = [MARKER, f"## 🧾 Receipts: {HEAD.get(receipt['verdict'], receipt['verdict'])}", ""]
    if receipt.get("outcome"):
        out += [f"Outcome: **{receipt['outcome']}** · assurance: {receipt.get('assurance', 'ci-base')}", ""]
    if receipt.get("incomplete"):
        out += ["**Missing or untrustworthy evidence**", ""] + [f"- ⚠️ {_cell(x)}" for x in receipt["incomplete"]] + [""]

    if receipt["claims"]:
        out += ["**What the PR claims vs what Receipts verified**", "", "| | Claim | Evidence |", "|---|---|---|"]
        out += [f"| {ICON[c['status']]} | {_cell(c['text'])} | {_cell(c['evidence'])} |" for c in receipt["claims"]]
    else:
        out += ["_The PR description makes no checkable claims._"]
    out += ["", "**Checks (run by Receipts, not the author)**", ""]
    out += [f"- {'✅' if c['passed'] else '❌'} {c['name']}: `{_cell(c['run'])}` exited {c['exit_code']} ({c['seconds']}s)"
            for c in receipt["checks"]] or ["- ⚠️ No checks in the contract"]

    risky = [r for r in rows if r["score"] > 0][:5]
    out += ["", f"**What actually changed:** {len(rows)} file(s), +{total_add} −{total_rem}", ""]
    if risky:
        out += ["**👀 Look here first**", ""]
        out += [f"{i}. `{r['file']}` ({r['status']}, +{r['add']} −{r['rem']}): {', '.join(r['tags'])}"
                for i, r in enumerate(risky, 1)]
        out.append("")
    for n in notes:
        out.append(f"> ⚠️ {n}")
    if notes:
        out.append("")
    if receipt["problems"]:
        out += ["**Problems**", ""] + [f"- {_cell(p)}" for p in receipt["problems"]] + [""]

    rest = [r for r in rows if r not in risky]
    if rest:
        out += ["<details><summary>All other changed files</summary>", ""]
        out += [f"- `{r['file']}` ({r['status']}, +{r['add']} −{r['rem']})" for r in rest[:100]]
        out += ["", "</details>", ""]
    sig = receipt.get("signature", {})
    out.append(f"<sub>Receipt #{receipt['id']} · contract from {receipt.get('contract_source')} · "
               f"{sig.get('alg', 'unsigned')} · [Receipts](https://github.com/aichallenge20m-ui/receipts)</sub>")
    return "\n".join(out) + "\n"
