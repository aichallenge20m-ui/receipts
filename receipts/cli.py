"""receipts: command line."""

import argparse
import json
import os
import sys

from . import __version__
from . import contract as ct
from .state import repo_root, snapshot
from .verify import render, verify


def _new_baseline(root, checks=()):
    from . import toolchain
    from .testconfig import hidden_config
    files = snapshot(root)
    baseline = {"files": files}
    hidden = hidden_config(root, files)
    baseline["hidden_test_config"] = hidden  # git-ignored test settings that were already here
    baseline["toolchain"] = toolchain.record(root, checks)
    return baseline


def _ask(prompt):
    """input(), but '' when nobody can answer. On Windows an empty input device looks like a terminal."""
    try:
        return input(prompt)
    except EOFError:
        return ""


def _lock_now(root, contract):
    _, cpath, bpath = ct.paths(root)
    baseline = _new_baseline(root, contract["checks"])
    ct.save_json(cpath, contract)
    ct.save_json(bpath, baseline)
    c_hash, b_hash = ct.canonical_hash(contract), ct.canonical_hash(baseline)
    ct.write_lock(root, c_hash, b_hash, contract=contract)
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
    reqs, info = None, None
    if a.dod or a.require:
        from . import dod
        try:
            reqs, info = dod.build(a.task, root, [c["name"] for c in checks],
                                   template_name=a.dod or "none", extra=a.require, checks=checks)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
    contract = ct.draft(a.task, checks, allowed=a.allow, require_change=not a.no_change_required,
                        requirements=reqs)
    if a.smart:
        contract["smart"] = True
    if a.allow_test_config:
        contract["test_config"] = "allow"
    if a.allow_special_cases:
        contract["special_cases"] = "allow"
    c_hash, n = _lock_now(root, contract)
    print(f"Contract drafted and locked for: {a.task}")
    print(f"  checks:   " + (", ".join(f"{c['name']} (`{c['run']}`)" for c in checks) or "NONE: add one with --check"))
    print(f"  scope:    {', '.join(contract['scope']['allowed'])}")
    print(f"  protected: existing tests and CI files")
    print(f"  baseline: {n} files · lock {c_hash[:12]}")
    if reqs:
        from . import dod
        print(f"  definition of done ({_dod_source(info)}):")
        print("\n".join("  " + line for line in dod.describe(reqs)))
        for note in info.get("notes", []):
            print(f"  note: {note}")
    print("\nIf you edit .receipts/contract.json, run `receipts approve` yourself to re-lock it.")
    print("Then let the agent work. When it says done, run `receipts verify`.")
    return 0


def _dod_source(info):
    if info["template"] is None:
        return "custom requirements only" if info.get("asked") == "none" else "no template matched the task; generic"
    how = f"matched '{info['matched']}'" if info.get("matched") else "chosen"
    langs = ", ".join(info["project"]["languages"]) or "unknown language"
    return f"{info['template']} template, {how} · {langs}"


def _detect_agent(root):
    """Which coding agent this repo is set up for, from files it leaves behind."""
    has = lambda *p: os.path.exists(os.path.join(root, *p))
    if has(".claude") or has("CLAUDE.md"):
        return "claude"
    if has(".cursor") or has(".cursorrules"):
        return "cursor"
    if has(".codex"):
        return "codex"
    if has(".github", "copilot-instructions.md"):
        return "copilot"
    return None


def cmd_quickstart(a):
    """One command: lock the task with a definition of done, and wire in the agent's verify gate."""
    from . import integrations as it
    root = repo_root()
    agent = a.agent or _detect_agent(root)
    if not a.task:
        found = ct.detect_checks(root)
        print("Receipts quickstart\n")
        print("  checks found: " + (", ".join(f"{c['name']} (`{c['run']}`)" for c in found) or
                                   "none. Add one with --check name='command'"))
        print(f"  agent found:  {agent or 'none'}" + ("" if agent else " (use --agent claude|codex|cursor|copilot)"))
        print('\nRun it with the task you\'re about to give the agent:\n  receipts quickstart --task "fix the login '
              'timeout"' + ("" if agent else " --agent claude"))
        return 0
    _, cpath, _ = ct.paths(root)
    if os.path.exists(cpath) and not a.force:
        print("A task is already locked here. Use --force to replace it with a new one.", file=sys.stderr)
        return 2
    init_args = argparse.Namespace(task=a.task, check=a.check, allow=a.allow, no_detect=False, no_change_required=False,
                                   force=True, holdout=None, holdout_cmd="python3 -m pytest -q {holdout}",
                                   dod="auto", require=None, smart=False, allow_test_config=False,
                                   allow_special_cases=False)
    code = cmd_init(init_args)
    if code:
        return code
    print()
    if agent == "claude":
        path, changed = it.install_claude(root)
        print(f"Claude Code: {'added' if changed else 'already has'} the verify gate and Scope Guard ({path})")
        print("  (If you use the Receipts Claude Code plugin, remove these two hooks from that file, or the checks run twice.)")
    elif agent == "codex":
        path, changed = it.install_codex(root)
        print(f"Codex: {'added' if changed else 'already has'} the verify gate ({path}); approve it with /hooks")
    elif agent == "cursor":
        path, changed, double = it.install_cursor(root)
        print(f"Cursor: {'added' if changed else 'already has'} the verify gate ({path})")
        if double:
            print("  ⚠️  The Claude Code hook is installed too, and Cursor runs both. Keep one.")
    elif agent == "copilot":
        path, changed = it.install_copilot(root)
        print(f"Copilot: {'added' if changed else 'already has'} the instructions ({path}); advisory only")
    else:
        print("No agent hook installed (none detected). Pass --agent, or run `receipts verify` yourself when the agent says done.")
    print("\nNext:\n  1. Give the agent the task.\n  2. When it says done, Receipts checks it"
          + (" automatically." if agent in ("claude", "codex", "cursor") else ": run `receipts verify`."))
    print("  3. `receipts resume` prints a handoff brief at any time.")
    return 0


def cmd_dod(a):
    """Preview the definition of done for a task without locking anything."""
    from . import dod
    root = repo_root()
    detected = ct.detect_checks(root)
    try:
        reqs, info = dod.build(a.task, root, [c["name"] for c in detected], template_name=a.template,
                               extra=a.require, checks=detected)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps({"requirements": reqs, **info}, indent=2))
        return 0
    print(f"Definition of done for: {a.task}")
    print(f"  {_dod_source(info)}")
    print("\n".join(dod.describe(reqs)))
    for note in info.get("notes", []):
        print(f"note: {note}")
    print(f"\nLock it with: receipts init --task \"{a.task}\" --dod {info['template'] or 'auto'}")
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
    from . import dod
    lock = ct.read_lock(root) or {}
    weaker = dod.weakening(lock.get("contract"), contract)
    if weaker:
        print("\n⚠️  This contract asks for LESS than the one you approved before:")
        print("\n".join(f"   • {w}" for w in weaker))
        if _ask("Type WEAKEN to accept this: ").strip() != "WEAKEN":
            print("Not approved.")
            return 1
    elif lock and "contract" not in lock:
        print("\n(The previous approval predates v0.7, so weakening can't be compared.)")
    typed = _ask(f"\nType the first 6 characters of the hash to approve ({c_hash[:6]}): ").strip()
    if typed != c_hash[:6]:
        print("Not approved.")
        return 1
    baseline = ct.load_json(bpath) if os.path.exists(bpath) and not a.rebaseline \
        else _new_baseline(root, contract.get("checks", []))
    ct.save_json(bpath, baseline)
    ct.write_lock(root, c_hash, ct.canonical_hash(baseline), contract=contract)
    print(f"Approved and locked: {c_hash[:12]}")
    return 0


def cmd_verify(a):
    root = repo_root()
    text = a.claim or ""
    if a.claim_file:
        text = sys.stdin.read() if a.claim_file == "-" else open(a.claim_file, encoding="utf-8").read()
    r = verify(root, claim_text=text, strict=a.strict, timeout=a.timeout, base=a.base, sign=not a.no_sign,
               isolated=a.isolated, smart=a.smart, mutate=a.mutate)
    print(json.dumps(r, indent=2) if a.json else render(r))
    if a.markdown_out:
        with open(a.markdown_out, "w", encoding="utf-8") as fh:
            fh.write("```\n" + render(r) + "\n```\n")
    if a.pr_markdown_out:
        if not a.base:
            print("--pr-markdown-out needs --base", file=sys.stderr)
            return 2
        from . import pr
        with open(a.pr_markdown_out, "w", encoding="utf-8") as fh:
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
    from .verify import is_stale
    with open(a.file, encoding="utf-8") as fh:
        receipt = json.load(fh)
    ok, msg = check(receipt, trusted_public_key=a.key)
    print(("✅ " if ok else "❌ ") + msg)
    if not ok:
        return 1
    print(f"   receipt #{receipt.get('id')} · {receipt.get('outcome') or receipt.get('verdict')} · task: {receipt.get('task')}")
    if a.no_stale:
        return 0
    # Staleness only makes sense for a receipt that sits in its repo's .receipts/ folder.
    parts = os.path.abspath(a.file).split(os.sep)
    if ".receipts" not in parts:
        print("   (receipt is outside a repo's .receipts/ folder: staleness not checked)")
        return 0
    root = os.sep.join(parts[:len(parts) - 1 - parts[::-1].index(".receipts")]) or os.sep
    stale = is_stale(root, receipt)
    if stale:
        print("⚠️ STALE: files in this repo changed after the receipt was written; it no longer describes "
              "the current code. Run `receipts verify` again.")
        return 3
    if stale is None:
        print("   (receipt predates v0.6: no tree hash, so staleness can't be checked)")
    return 0


def cmd_key(a):
    from .signing import identity
    alg, ident = identity()
    if alg == "ed25519":
        print(f"Ed25519 public key (share it so others can pin your receipts):\n{ident}\n\n"
              f"Verify with: receipts check RECEIPT.json --key {ident}\n"
              f"or set RECEIPTS_TRUSTED_KEY={ident}")
    else:
        print(f"HMAC key id {ident}. HMAC receipts can only be checked on this machine. "
              "Install the signing extra for shareable signatures: pip install 'ryze-receipts[sign]'")
    return 0


def cmd_checkpoint(a):
    from . import checkpoint
    try:
        cp = checkpoint.create(repo_root(), note=a.message or "")
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 2
    state = f"verified (receipt #{cp['receipt']['id']})" if cp["verified"] else "not verified: no receipt for exactly these files"
    print(f"Checkpoint {cp['id']} saved · {state}")
    print(f"  {len(cp['changes']['added'])} added, {len(cp['changes']['modified'])} modified, "
          f"{len(cp['changes']['deleted'])} deleted since the task started")
    print(f"  resume: receipts resume {cp['id']}   ·   roll back: receipts restore {cp['id']}")
    return 0


def cmd_checkpoints(a):
    from . import checkpoint
    cps = checkpoint.list_all(repo_root())
    if not cps:
        print("No checkpoints yet. `receipts checkpoint` saves one; every VERIFIED receipt saves one automatically.")
        return 0
    for cp in cps:
        flag = "✅ verified" if cp.get("verified") else "·  unverified"
        bad = "" if cp["_valid"] else "  ⚠️ INVALID SIGNATURE"
        ch = cp["changes"]
        n = len(ch["added"]) + len(ch["modified"]) + len(ch["deleted"])
        print(f"{cp['id']}  {cp['created']}  {flag:<13} {cp['kind']:<14} {n} file(s) changed  {cp.get('note','')}{bad}")
    return 0


def cmd_resume(a):
    from . import checkpoint
    root = repo_root()
    try:
        cp = checkpoint.get(root, a.id)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 2
    if cp is None:
        print("No checkpoint found. Save one with `receipts checkpoint`.", file=sys.stderr)
        return 2
    text = checkpoint.resume_brief(root, cp)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"Wrote the resume brief to {a.out}")
    else:
        print(text)
    return 0


def cmd_restore(a):
    from . import checkpoint
    root = repo_root()
    try:
        cp = checkpoint.get(root, a.id)
        if cp is None:
            print(f"No checkpoint '{a.id}'. See `receipts checkpoints`.", file=sys.stderr)
            return 2
        writes, deletes = checkpoint.plan_restore(root, cp)
    except (RuntimeError, checkpoint.RestoreError) as e:
        print(f"Can't restore: {e}", file=sys.stderr)
        return 2
    if not writes and not deletes:
        print(f"Files already match checkpoint {cp['id']}. Nothing to do.")
        return 0
    print(f"Restoring checkpoint {cp['id']} ({cp['created']}, {'verified' if cp.get('verified') else 'unverified'}):")
    for rel in sorted(writes):
        print(f"  write  {rel}")
    for rel in deletes:
        print(f"  delete {rel}")
    if a.dry_run:
        print("(dry run: nothing changed)")
        return 0
    if not a.yes:
        if not sys.stdin.isatty():
            print("Add --yes to restore (the current state is saved first, so it can be undone).", file=sys.stderr)
            return 2
        answer = _ask("Type restore to continue: ").strip()
        if not answer:
            print("\nNot restored. Add --yes to restore without being asked.", file=sys.stderr)
            return 2
        if answer != "restore":
            print("Not restored.")
            return 1
    backup, writes, deletes = checkpoint.restore(root, cp)
    print(f"Restored {len(writes)} file(s), deleted {len(deletes)}. "
          f"The previous state is checkpoint {backup['id']}: `receipts restore {backup['id']}` undoes this.")
    return 0


def cmd_cache(a):
    from . import smart
    n = smart.clear(repo_root())
    print(f"Cleared {n} stored result(s) for this repo.")
    return 0


def cmd_hook(a):
    from .integrations import stop_hook
    return stop_hook(a.agent)


def cmd_mcp(a):
    from .mcp import serve
    return serve(root=a.root)


def cmd_guard(a):
    from .guard import claude_pretooluse
    return claude_pretooluse()


def cmd_install(a):
    from . import integrations as it
    root = repo_root()
    if a.target == "claude":
        path, changed = it.install_claude(root, user_level=a.user)
        print(("Added Receipts hooks to " if changed else "Already installed in ") + path)
        print("  • Scope Guard: blocks edits outside the task's scope, to existing tests, or to Receipts' files")
        print("  • Verify gate: Claude can't finish until `receipts verify` passes (max 3 retries)")
    elif a.target == "cursor":
        path, changed, double = it.install_cursor(root)
        print(("Added the Receipts stop hook to " if changed else "Already installed in ") + path)
        print("  • Verify gate: unverified work comes back to the agent as a follow-up message (max 3 retries)")
        print("  • Not enforced in Cursor: Scope Guard (edits aren't blocked before they happen)")
        if double:
            print("  ⚠️  .claude/settings.json also has the Receipts Stop hook, and Cursor runs Claude hooks too, so "
                  "verification may run twice. Keep one of them.")
    elif a.target == "codex":
        path, changed = it.install_codex(root)
        print(("Added the Receipts Stop hook to " if changed else "Already installed in ") + path)
        print("  • Verify gate: Codex continues working until `receipts verify` passes (max 3 retries)")
        print("  • Codex only loads project hooks for trusted projects; review it with /hooks")
        print("  • Not enforced in Codex: Scope Guard")
    elif a.target == "copilot":
        path, changed = it.install_copilot(root)
        print(("Added the Receipts definition of done to " if changed else "Already present in ") + path)
        print("  • Instructions only: Copilot is asked to run `receipts verify`; nothing forces it. Use CI to enforce.")
    elif a.target == "mcp":
        clients = it.MCP_CLIENTS if a.client == "all" else [a.client]
        for client in clients:
            path, changed = it.install_mcp(root, client)
            print(f"{client}: " + ("registered the Receipts MCP server in " if changed else "already registered in ") + path)
        print("  • MCP gives the agent tools (status, verify, checkpoint, resume). Calling them is up to the agent;")
        print("    enforce with the stop hook (`receipts install claude|codex|cursor`) or CI.")
    else:
        path, changed = it.install_agents_md(root)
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


def _safe_output():
    """Receipts prints ✅/❌. On Windows, piped output (CI, agent hooks) uses the old code page, which can't
    encode them and would crash. Piped output becomes UTF-8; a console keeps its encoding but never crashes."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if enc == "utf8" or not hasattr(stream, "reconfigure"):
            continue
        try:
            tty = stream.isatty()
        except (ValueError, OSError):
            tty = False
        try:
            stream.reconfigure(errors="replace") if tty else stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv=None):
    _safe_output()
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
    i.add_argument("--dod", metavar="TEMPLATE",
                   help="Add a numbered definition of done: auto (from the task text) or one of "
                        "bugfix, feature, refactor, docs, dependency, security, auth")
    i.add_argument("--require", "-r", action="append",
                   help="Extra requirement a person will judge (repeatable)")
    i.add_argument("--smart", action="store_true",
                   help="Turn on Smart Verify for this task (also used by the agent hooks)")
    i.add_argument("--allow-test-config", action="store_true",
                   help="The task is about test settings: trust changes to pytest.ini, conftest.py, package.json "
                        "scripts etc. without re-running with the original ones")
    i.add_argument("--allow-special-cases", action="store_true",
                   help="The task asks for special-cased values or code that knows it is being tested: don't hold "
                        "that against the result")
    i.set_defaults(fn=cmd_init)

    q = sub.add_parser("quickstart", help="One command to start: lock the task and wire in your agent")
    q.add_argument("--task", "-t", help="The task you're about to give the agent")
    q.add_argument("--agent", choices=["claude", "codex", "cursor", "copilot", "none"],
                   help="Default: detected from the repo (.claude/, .cursor/, .codex/ ...)")
    q.add_argument("--check", "-c", action="append", help="name=command, if the test command isn't detected")
    q.add_argument("--allow", "-a", action="append", help="Glob of files the agent may change (default: all)")
    q.add_argument("--force", action="store_true", help="Replace an existing locked task")
    q.set_defaults(fn=cmd_quickstart)

    dm = sub.add_parser("demo", help="Watch Receipts catch a false \"done\" in a throwaway project (30 seconds)")
    dm.add_argument("--keep", action="store_true", help="Keep the demo project afterwards")
    dm.set_defaults(fn=lambda a: __import__("receipts.demo", fromlist=["run"]).run(keep=a.keep))

    d = sub.add_parser("dod", help="Preview the definition of done for a task (locks nothing)")
    d.add_argument("--task", "-t", required=True)
    d.add_argument("--template", default="auto", help="auto, or a template name")
    d.add_argument("--require", "-r", action="append", help="Extra requirement a person will judge")
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_dod)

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
    v.add_argument("--isolated", action="store_true",
                   help="Run checks in a temporary copy so they can't change the candidate files")
    v.add_argument("--smart", action="store_true",
                   help="Reuse passes for identical inputs and fail fast on affected tests (see docs/smart-verify.md)")
    v.add_argument("--mutate", type=int, default=0, metavar="N",
                   help="Plant up to N small bugs in the changed lines (temporary copy) and report how many the tests catch")
    v.set_defaults(fn=cmd_verify)

    cp = sub.add_parser("checkpoint", help="Save the task's current state (signed, outside the repo)")
    cp.add_argument("-m", "--message", help="A note to remember this state by")
    cp.set_defaults(fn=cmd_checkpoint)

    cl = sub.add_parser("checkpoints", help="List this task's checkpoints")
    cl.set_defaults(fn=cmd_checkpoints)

    rs = sub.add_parser("resume", help="Print a factual handoff brief for the next agent or person")
    rs.add_argument("id", nargs="?", default="latest", help="Checkpoint id, 'latest' (default) or 'verified'")
    rs.add_argument("--out", help="Write the brief to this file")
    rs.set_defaults(fn=cmd_resume)

    rt = sub.add_parser("restore", help="Roll the files back to a checkpoint (undoable)")
    rt.add_argument("id", help="Checkpoint id (prefix), 'latest' or 'verified'")
    rt.add_argument("--yes", action="store_true", help="Don't ask for confirmation")
    rt.add_argument("--dry-run", action="store_true", help="Show what would change, change nothing")
    rt.set_defaults(fn=cmd_restore)

    sc = sub.add_parser("cache", help="Smart Verify evidence store")
    sc.add_argument("action", choices=["clear"])
    sc.set_defaults(fn=cmd_cache)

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
    k.add_argument("--key", help="Trusted Ed25519 public key (base64) to pin the signer (or RECEIPTS_TRUSTED_KEY)")
    k.add_argument("--no-stale", action="store_true", help="Skip the check that files haven't changed since")
    k.set_defaults(fn=cmd_check)

    ky = sub.add_parser("key", help="Show this machine's signing key, to share for pinning")
    ky.set_defaults(fn=cmd_key)

    h = sub.add_parser("hook", help="Run as an agent hook (reads the event from stdin)")
    h.add_argument("agent", choices=["claude", "codex", "cursor"])
    h.set_defaults(fn=cmd_hook)

    g = sub.add_parser("guard", help="Scope Guard: run as a pre-tool hook (reads the event from stdin)")
    g.add_argument("agent", choices=["claude"])
    g.set_defaults(fn=cmd_guard)

    ins = sub.add_parser("install", help="Wire Receipts into an agent")
    ins.add_argument("target", choices=["claude", "cursor", "codex", "copilot", "mcp", "agents-md"])
    ins.add_argument("--client", default="claude", choices=["claude", "cursor", "vscode", "codex", "all"],
                     help="For `install mcp`: which client's config to write (default claude)")
    ins.add_argument("--user", action="store_true", help="Claude: install in ~/.claude instead of this repo")
    ins.set_defaults(fn=cmd_install)

    m = sub.add_parser("mcp", help="Run the Receipts MCP server on stdio (started by your agent, not by you)")
    m.add_argument("--root", help="Repository to work in (default: the current directory)")
    m.set_defaults(fn=cmd_mcp)

    e = sub.add_parser("export", help="Write receipts.contract.json for CI")
    e.set_defaults(fn=cmd_export)

    s = sub.add_parser("show", help="Print the current contract")
    s.set_defaults(fn=cmd_show)

    a = p.parse_args(argv)
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
