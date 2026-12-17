"""receipts: command line."""

import argparse
import json
import os
import sys

from . import __version__
from . import contract as ct
from .state import repo_root, snapshot
from .verify import render, verify


def _lock_now(root, contract):
    _, cpath, bpath = ct.paths(root)
    baseline = {"files": snapshot(root)}
    ct.save_json(cpath, contract)
    ct.save_json(bpath, baseline)
    c_hash, b_hash = ct.canonical_hash(contract), ct.canonical_hash(baseline)
    ct.write_lock(root, c_hash, b_hash)
    return c_hash, len(baseline["files"])


def cmd_init(a):
    root = repo_root()
    _, cpath, _ = ct.paths(root)
    if os.path.exists(cpath) and not a.force:
        print("A contract already exists. Use --force to start a new task.", file=sys.stderr)
        return 2
    checks = []
    for spec in a.check or []:
        if "=" not in spec:
            print(f"--check must look like name=command, got: {spec}", file=sys.stderr)
            return 2
        name, run = spec.split("=", 1)
        checks.append({"name": name.strip(), "run": run.strip()})
    if not a.no_detect:
        names = {c["name"] for c in checks}
        checks += [c for c in ct.detect_checks(root) if c["name"] not in names]
    if a.holdout:
        src = os.path.abspath(a.holdout)
        if not os.path.isdir(src):
            print(f"--holdout must be a folder of tests, got: {a.holdout}", file=sys.stderr)
            return 2
        ct.store_holdout(root, src)
        checks.append({"name": "hidden tests", "run": a.holdout_cmd})
        if src.startswith(os.path.abspath(root) + os.sep):
            print(f"⚠️  {a.holdout} is inside the repo. Delete it (or move it out) so the agent can't read it;"
                  " a private copy is stored outside the repo.")
    contract = ct.draft(a.task, checks, allowed=a.allow, require_change=not a.no_change_required)
    c_hash, n = _lock_now(root, contract)
    print(f"Contract drafted and locked for: {a.task}")
    print(f"  checks:   " + (", ".join(f"{c['name']} (`{c['run']}`)" for c in checks) or "NONE: add one with --check"))
    print(f"  scope:    {', '.join(contract['scope']['allowed'])}")
    print(f"  protected: existing tests and CI files")
    print(f"  baseline: {n} files · lock {c_hash[:12]}")
    print("\nIf you edit .receipts/contract.json, run `receipts approve` yourself to re-lock it.")
    print("Then let the agent work. When it says done, run `receipts verify`.")
    return 0


def cmd_approve(a):
    root = repo_root()
    _, cpath, bpath = ct.paths(root)
    if not os.path.exists(cpath):
        print("No contract. Run `receipts init` first.", file=sys.stderr)
        return 2
    contract = ct.load_json(cpath)
    c_hash = ct.canonical_hash(contract)
    if not sys.stdin.isatty():
        print("`receipts approve` must be run by a person in a terminal, not by an agent.", file=sys.stderr)
        return 2
    print(json.dumps(contract, indent=2))
    typed = input(f"\nType the first 6 characters of the hash to approve ({c_hash[:6]}): ").strip()
    if typed != c_hash[:6]:
        print("Not approved.")
        return 1
    baseline = ct.load_json(bpath) if os.path.exists(bpath) and not a.rebaseline else {"files": snapshot(root)}
    ct.save_json(bpath, baseline)
    ct.write_lock(root, c_hash, ct.canonical_hash(baseline))
    print(f"Approved and locked: {c_hash[:12]}")
    return 0


def cmd_verify(a):
    root = repo_root()
    text = a.claim or ""
    if a.claim_file:
        text = sys.stdin.read() if a.claim_file == "-" else open(a.claim_file).read()
    r = verify(root, claim_text=text, strict=a.strict, timeout=a.timeout, base=a.base, sign=not a.no_sign)
    print(json.dumps(r, indent=2) if a.json else render(r))
    if a.markdown_out:
        with open(a.markdown_out, "w") as fh:
            fh.write("```\n" + render(r) + "\n```\n")
    if a.pr_markdown_out:
        if not a.base:
            print("--pr-markdown-out needs --base", file=sys.stderr)
            return 2
        from . import pr
        with open(a.pr_markdown_out, "w") as fh:
            fh.write(pr.render(r, pr.numstat(root, a.base)))
    return r["exit"]


def cmd_canary(a):
    from . import canary
    root = repo_root()
    r = canary.run(root, a.version, config_path=a.config, watch=a.watch, max_wait_minutes=a.max_wait,
                   out=(None if a.json else print) if a.watch else None, config_ref=a.config_ref)
    print(json.dumps(r, indent=2) if a.json else canary.render(r))
    return r["exit"]


def cmd_check(a):
    from .signing import check
    with open(a.file) as fh:
        receipt = json.load(fh)
    ok, msg = check(receipt, trusted_public_key=a.key)
    print(("✅ " if ok else "❌ ") + msg)
    if ok:
        print(f"   receipt #{receipt.get('id')} · {receipt.get('verdict')} · task: {receipt.get('task')}")
    return 0 if ok else 1


def cmd_hook(a):
    from .integrations import claude_stop_hook
    return claude_stop_hook()


def cmd_guard(a):
    from .guard import claude_pretooluse
    return claude_pretooluse()


def cmd_install(a):
    from .integrations import install_agents_md, install_claude
    root = repo_root()
    if a.target == "claude":
        path, changed = install_claude(root, user_level=a.user)
        print(("Added Receipts hooks to " if changed else "Already installed in ") + path)
        print("  • Scope Guard: blocks edits outside the task's scope, to existing tests, or to Receipts' files")
        print("  • Verify gate: Claude can't finish until `receipts verify` passes (max 3 retries)")
    else:
        path, changed = install_agents_md(root)
        print(("Added the Receipts definition of done to " if changed else "Already present in ") + path)
    return 0


def cmd_export(a):
    from .verify import COMMITTED_CONTRACT
    root = repo_root()
    _, cpath, _ = ct.paths(root)
    if not os.path.exists(cpath):
        print("No contract. Run `receipts init` first.", file=sys.stderr)
        return 2
    c = ct.load_json(cpath)
    c["task"] = "any pull request"
    ct.save_json(os.path.join(root, COMMITTED_CONTRACT), c)
    print(f"Wrote {COMMITTED_CONTRACT}. Commit it to your main branch; CI reads it from there.")
    return 0


def cmd_show(a):
    root = repo_root()
    _, cpath, _ = ct.paths(root)
    if not os.path.exists(cpath):
        print("No contract.", file=sys.stderr)
        return 2
    print(json.dumps(ct.load_json(cpath), indent=2))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="receipts", description="Proof, not promises, for AI agents' \"done\".")
    p.add_argument("--version", action="version", version=f"receipts {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("init", help="Draft and lock the definition of done before the agent starts")
    i.add_argument("--task", "-t", required=True, help="What the agent is supposed to do")
    i.add_argument("--check", "-c", action="append", help="name=command, e.g. tests='pytest -q' (repeatable)")
    i.add_argument("--allow", "-a", action="append", help="Glob of files the agent may change (repeatable)")
    i.add_argument("--no-detect", action="store_true", help="Don't auto-detect test/build commands")
    i.add_argument("--no-change-required", action="store_true", help="Allow 'done' with no file changes")
    i.add_argument("--force", action="store_true", help="Replace an existing contract")
    i.add_argument("--holdout", help="Folder of hidden tests, stored outside the repo (catches hardcoded answers)")
    i.add_argument("--holdout-cmd", default="python3 -m pytest -q {holdout}",
                   help="Command for hidden tests; {holdout} is replaced with their private folder")
    i.set_defaults(fn=cmd_init)

    ap = sub.add_parser("approve", help="Re-lock after a person edits the contract")
    ap.add_argument("--rebaseline", action="store_true", help="Also take a fresh baseline snapshot")
    ap.set_defaults(fn=cmd_approve)

    v = sub.add_parser("verify", help="Check the agent's work and print a receipt")
    v.add_argument("--claim", help="The agent's final message, as text")
    v.add_argument("--claim-file", help="File with the agent's final message ('-' for stdin)")
    v.add_argument("--strict", action="store_true", help="Fail if any claim has no evidence")
    v.add_argument("--json", action="store_true", help="Print the full receipt as JSON")
    v.add_argument("--timeout", type=int, default=600, help="Seconds per check (default 600)")
    v.add_argument("--base", help="CI mode: compare against this git ref and read the contract from it")
    v.add_argument("--no-sign", action="store_true", help="Don't sign the receipt")
    v.add_argument("--markdown-out", help="Also write the receipt as Markdown to this file")
    v.add_argument("--pr-markdown-out", help="CI: write a PR review comment (claims vs changes, risk flags)")
    v.set_defaults(fn=cmd_verify)

    cn = sub.add_parser("canary", help="After deploy: is the new version serving traffic and healthy?")
    cn.add_argument("--version", required=True, help="Version/commit that was deployed (replaces {version})")
    cn.add_argument("--config", help="File with the canary block (default: contract files)")
    cn.add_argument("--config-ref", help="Read limits from this git ref's receipts.contract.json (e.g. origin/main)")
    cn.add_argument("--watch", action="store_true", help="Keep sampling until verified, failed or out of time")
    cn.add_argument("--max-wait", type=float, help="Minutes to keep watching (default 3x the window)")
    cn.add_argument("--json", action="store_true")
    cn.set_defaults(fn=cmd_canary)

    k = sub.add_parser("check", help="Check a receipt's signature")
    k.add_argument("file", help="Receipt JSON, e.g. .receipts/latest.json")
    k.add_argument("--key", help="Trusted Ed25519 public key (base64) to pin the signer")
    k.set_defaults(fn=cmd_check)

    h = sub.add_parser("hook", help="Run as an agent hook (reads the event from stdin)")
    h.add_argument("agent", choices=["claude"])
    h.set_defaults(fn=cmd_hook)

    g = sub.add_parser("guard", help="Scope Guard: run as a pre-tool hook (reads the event from stdin)")
    g.add_argument("agent", choices=["claude"])
    g.set_defaults(fn=cmd_guard)

    ins = sub.add_parser("install", help="Wire Receipts into an agent")
    ins.add_argument("target", choices=["claude", "agents-md"])
    ins.add_argument("--user", action="store_true", help="Claude: install in ~/.claude instead of this repo")
    ins.set_defaults(fn=cmd_install)

    e = sub.add_parser("export", help="Write receipts.contract.json for CI")
    e.set_defaults(fn=cmd_export)

    s = sub.add_parser("show", help="Print the current contract")
    s.set_defaults(fn=cmd_show)

    a = p.parse_args(argv)
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
