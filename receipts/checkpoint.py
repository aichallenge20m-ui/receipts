"""Checkpoints and recovery (v0.9).

A checkpoint records the exact state of a task's files at a moment, plus what was proven about
that state (the receipt, if one was written for exactly these files). It lets you:

  * hand a half-finished task to another agent or person with a factual brief (`receipts resume`)
  * roll the files back to a known state when an agent makes things worse (`receipts restore`)

Design rules:
  * Checkpoints live outside the repo and are signed, so an agent can't plant a fake "verified" one.
  * A checkpoint only says "verified" if a receipt exists whose tree hash equals the checkpoint's.
  * Restore checks every byte it will write against its recorded SHA-256 before touching anything,
    saves the current state as a checkpoint first (so a restore can be undone), and refuses when
    the contract changed or content can't be recovered exactly.
"""

import hashlib
import json
import os
import subprocess
import time

from . import contract as ct
from . import integrity, signing
from .state import RECEIPTS_DIR, diff, snapshot


def _home():
    return os.environ.get("RECEIPTS_HOME", os.path.join(os.path.expanduser("~"), ".receipts"))


def store_dir(root):
    repo_id = hashlib.sha256(os.path.abspath(root).encode()).hexdigest()[:16]
    return os.path.join(_home(), "checkpoints", repo_id)


def _obj_path(root, digest):
    return os.path.join(store_dir(root), "objects", digest[:2], digest[2:])


def _safe(rel):
    parts = rel.split("/")
    return not (rel.startswith("/") or ".." in parts or parts[0] in (".git", RECEIPTS_DIR) or "\\" in rel)


def _save_object(root, rel):
    """Copy a file into the content store. Returns its digest, or None if unreadable."""
    try:
        with open(os.path.join(root, rel), "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    digest = hashlib.sha256(data).hexdigest()
    path = _obj_path(root, digest)
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    return digest


def _load_object(root, digest):
    """Content for a digest from the store, or from git (HEAD / index) when it matches exactly."""
    try:
        with open(_obj_path(root, digest), "rb") as fh:
            data = fh.read()
        if hashlib.sha256(data).hexdigest() == digest:
            return data
    except OSError:
        pass
    return None


def _from_git(root, rel, digest):
    for spec in (f":{rel}", f"HEAD:{rel}"):
        try:
            data = subprocess.run(["git", "show", spec], cwd=root, capture_output=True, check=True).stdout
        except (subprocess.CalledProcessError, FileNotFoundError):
            continue
        if hashlib.sha256(data).hexdigest() == digest:
            return data
    return None


def _baseline(root):
    _, _, bpath = ct.paths(root)
    try:
        return ct.load_json(bpath)["files"]
    except (OSError, ValueError, KeyError):
        return None


def create(root, note="", kind="manual", extra_objects=()):
    """Save the current state. Returns the checkpoint dict."""
    _, cpath, _ = ct.paths(root)
    base = _baseline(root)
    if base is None or not os.path.exists(cpath):
        raise RuntimeError("No contract. Run `receipts init` first.")
    contract = ct.load_json(cpath)
    files = snapshot(root)
    changes = diff(base, files)
    stored = 0
    for rel in sorted(set(changes["added"] + changes["modified"]) | set(extra_objects)):
        if rel in files and _save_object(root, rel):
            stored += 1
    tree = integrity.tree_hash(files)

    receipt = None
    latest = os.path.join(root, RECEIPTS_DIR, "latest.json")
    try:
        with open(latest) as fh:
            r = json.load(fh)
        ok, _ = signing.check(r)
        if ok and r.get("tree_sha256") == tree and r.get("contract_sha256") == ct.canonical_hash(contract):
            receipt = r
    except (OSError, ValueError):
        pass

    cp = {
        "checkpoint_version": 1,
        "kind": kind,
        "note": integrity.redact(note or ""),
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "created_ts": time.time(),
        "task": contract.get("task"),
        "contract_sha256": ct.canonical_hash(contract),
        "tree_sha256": tree,
        "files": files,
        "changes": changes,
        "verified": bool(receipt),
        "receipt": _summary(receipt) if receipt else None,
    }
    cp["id"] = hashlib.sha256(json.dumps(cp, sort_keys=True).encode()).hexdigest()[:10]
    signing.sign(cp)
    integrity.atomic_write_json(os.path.join(store_dir(root), cp["id"] + ".json"), cp)
    cp["_stored_objects"] = stored
    return cp


def _summary(r):
    return {
        "id": r.get("id"), "outcome": r.get("outcome"), "verdict": r.get("verdict"),
        "checks": [{"name": c["name"], "passed": c["passed"]} for c in r.get("checks", [])],
        "requirements": [{"id": q["id"], "text": q["text"], "status": q["status"], "required": q.get("required", True)}
                         for q in r.get("requirements", [])],
        "problems": r.get("problems", []), "incomplete": r.get("incomplete", []),
        "fixes_for_agent": r.get("fixes_for_agent", []),
    }


def list_all(root):
    d = store_dir(root)
    out = []
    if os.path.isdir(d):
        for name in os.listdir(d):
            if name.endswith(".json"):
                cp = _read(os.path.join(d, name))
                if cp:
                    out.append(cp)
    return sorted(out, key=lambda c: (c.get("created_ts", 0), c.get("id", "")))


def _read(path):
    try:
        with open(path) as fh:
            cp = json.load(fh)
    except (OSError, ValueError):
        return None
    cp["_valid"], cp["_why"] = signing.check(cp)
    return cp


def get(root, cid=None):
    """A checkpoint by id prefix; the newest one if cid is None; 'verified' for the newest verified one."""
    cps = list_all(root)
    if cid in (None, "latest"):
        return cps[-1] if cps else None
    if cid == "verified":
        good = [c for c in cps if c.get("verified") and c["_valid"]]
        return good[-1] if good else None
    hits = [c for c in cps if c.get("id", "").startswith(cid)]
    if len(hits) > 1:
        raise RuntimeError(f"'{cid}' matches {len(hits)} checkpoints; use more characters.")
    return hits[0] if hits else None


# --------------------------------------------------------------------------- resume brief

def resume_brief(root, cp):
    """A factual handoff for the next agent or person. Plain Markdown, no guessing."""
    _, cpath, _ = ct.paths(root)
    contract = ct.load_json(cpath)
    lock = ct.read_lock(root) or {}
    now = snapshot(root)
    since = diff(cp["files"], now)
    moved = since["added"] + since["modified"] + since["deleted"]
    lines = [f"# Resume: {contract.get('task')}", ""]
    if not cp["_valid"]:
        lines += [f"> ⚠️ This checkpoint's signature is not valid ({cp['_why']}). Don't trust its claims.", ""]
    if cp["contract_sha256"] != ct.canonical_hash(contract) or lock.get("contract_sha256") != ct.canonical_hash(contract):
        lines += ["> ⚠️ The contract changed after this checkpoint (or isn't locked). Ask a person to confirm it.", ""]
    lines += [f"Checkpoint `{cp['id']}` · {cp['created']} · {cp['kind']}" + (f" · {cp['note']}" if cp["note"] else ""),
              ("Files are exactly as at the checkpoint." if not moved else
               f"Files changed since the checkpoint ({len(moved)}): " + ", ".join(moved[:15])), ""]
    r = cp.get("receipt")
    if r:
        lines += [f"## Proven at the checkpoint (receipt #{r['id']}: {r['outcome']})", ""]
    else:
        lines += ["## Not verified at the checkpoint", "",
                  "No receipt was written for exactly these files. Run `receipts verify` to find out where things stand.", ""]
    ch = cp["changes"]
    lines += ["## Work so far (compared with the start of the task)", "",
              f"- added: {', '.join(ch['added']) or 'none'}",
              f"- modified: {', '.join(ch['modified']) or 'none'}",
              f"- deleted: {', '.join(ch['deleted']) or 'none'}", ""]
    if r:
        if r["requirements"]:
            done = [q for q in r["requirements"] if q["status"] == "met"]
            left = [q for q in r["requirements"] if q["status"] != "met"]
            lines += ["## Definition of done", ""]
            lines += [f"- [x] {q['id']}: {q['text']}" for q in done]
            lines += [f"- [ ] {q['id']}: {q['text']} ({q['status']}{'' if q['required'] else ', advisory'})" for q in left]
            lines.append("")
        lines += ["## Checks at the checkpoint", ""]
        lines += [f"- {'pass' if c['passed'] else 'FAIL'}: {c['name']}" for c in r["checks"]] or ["- none"]
        lines.append("")
        if r["fixes_for_agent"] and r["outcome"] != "VERIFIED":
            lines += ["## What still needs fixing", ""] + [f"{i+1}. {f}" for i, f in enumerate(r["fixes_for_agent"])] + [""]
    scope = contract.get("scope", {})
    lines += ["## Rules", "",
              f"- Only change files matching: {', '.join(scope.get('allowed', ['**']))}",
              "- Don't edit or delete existing tests or CI files; add new tests instead.",
              "- Don't edit `.receipts/` or `~/.receipts`. Only a person re-approves the contract.",
              "- When you think you're done, run `receipts verify` and fix whatever it reports.", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- restore

class RestoreError(Exception):
    pass


def plan_restore(root, cp):
    """What a restore would do, with every byte to write already loaded and checked."""
    if not cp["_valid"]:
        raise RestoreError(f"checkpoint signature is not valid ({cp['_why']})")
    _, cpath, _ = ct.paths(root)
    if cp["contract_sha256"] != ct.canonical_hash(ct.load_json(cpath)):
        raise RestoreError("the contract changed after this checkpoint; restoring would mix two tasks")
    cur = snapshot(root)
    want = cp["files"]
    writes, deletes, missing = {}, [], []
    for rel in sorted(set(cur) | set(want)):
        if not _safe(rel):
            raise RestoreError(f"unsafe path in checkpoint: {rel}")
        if rel not in want:
            deletes.append(rel)
        elif cur.get(rel) != want[rel]:
            data = _load_object(root, want[rel])
            if data is None:
                data = _from_git(root, rel, want[rel])
            if data is None:
                missing.append(rel)
            else:
                writes[rel] = data
    if missing:
        raise RestoreError(f"{len(missing)} file(s) can't be recovered byte-for-byte: " + ", ".join(missing[:10]))
    return writes, deletes


def restore(root, cp):
    writes, deletes = plan_restore(root, cp)
    if not writes and not deletes:
        return None, writes, deletes
    # Save the present first, including every file the restore will overwrite or delete.
    backup = create(root, note=f"automatic, before restoring {cp['id']}", kind="before-restore",
                    extra_objects=list(writes) + deletes)
    for rel, data in writes.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path) or root, exist_ok=True)
        tmp = path + ".receipts-tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    for rel in deletes:
        try:
            os.remove(os.path.join(root, rel))
        except FileNotFoundError:
            pass
    return backup, writes, deletes
