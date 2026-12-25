"""Verification integrity helpers (v0.6): redaction, crash-safe writes, a verification lock,
tree identity for stale-evidence detection, and isolated check execution. Standard library only."""

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile

# Outcomes (v0.6). The legacy `verdict` field is still written; see LEGACY below and
# docs/verification-integrity.md for the mapping.
VERIFIED, FAILED, UNVERIFIED, BLOCKED, TAMPERED, INCOMPLETE = (
    "VERIFIED", "FAILED", "UNVERIFIED", "BLOCKED", "TAMPERED", "INCOMPLETE")
OUTCOMES = (VERIFIED, FAILED, UNVERIFIED, BLOCKED, TAMPERED, INCOMPLETE)
EXIT = {VERIFIED: 0, FAILED: 1, UNVERIFIED: 1, INCOMPLETE: 1, TAMPERED: 2, BLOCKED: 2}

# --------------------------------------------------------------------- redaction

_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED GITHUB TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED GITHUB TOKEN]"),
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}\b"), "[REDACTED API KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED AWS KEY]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"), "[REDACTED SLACK TOKEN]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{16,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)(\s*[:=]\s*)(['\"]?)[^\s'\"]{6,}\3"),
     r"\1\2[REDACTED]"),
]
_SECRET_ENV = re.compile(r"(?i)(TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|PRIVATE_KEY|CREDENTIAL)")


def _env_secrets():
    return sorted({v for k, v in os.environ.items() if _SECRET_ENV.search(k) and v and len(v) >= 8},
                  key=len, reverse=True)


def redact(text, counter=None):
    """Remove likely secrets from text. `counter` is a one-item list incremented per redaction."""
    if not isinstance(text, str) or not text:
        return text
    for value in _env_secrets():
        if value in text:
            n = text.count(value)
            text = text.replace(value, "[REDACTED ENV SECRET]")
            if counter is not None:
                counter[0] += n
    for rx, repl in _PATTERNS:
        text, n = rx.subn(repl, text)
        if counter is not None:
            counter[0] += n
    return text


def redact_obj(obj, counter):
    if isinstance(obj, str):
        return redact(obj, counter)
    if isinstance(obj, list):
        return [redact_obj(x, counter) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v, counter) for k, v in obj.items()}
    return obj

# ------------------------------------------------------------- crash-safe writes


def atomic_write_json(path, data):
    """Write JSON so a crash leaves either the old file or the new one, never half of one."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise

# ------------------------------------------------------------- verification lock


class LockHeld(Exception):
    pass


@contextlib.contextmanager
def verification_lock(receipts_dir):
    """One verification per repo at a time. Non-blocking: a second one gets LockHeld."""
    os.makedirs(receipts_dir, exist_ok=True)
    path = os.path.join(receipts_dir, "verify.lock")
    fh = open(path, "a+", encoding="utf-8")
    try:
        try:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise LockHeld(path)
            unlock = lambda: fcntl.flock(fh.fileno(), fcntl.LOCK_UN)  # noqa: E731
        except ImportError:  # Windows
            import msvcrt
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise LockHeld(path)
            unlock = lambda: (fh.seek(0), msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1))  # noqa: E731
        try:
            yield path
        finally:
            with contextlib.suppress(OSError):
                unlock()
    finally:
        fh.close()

# ------------------------------------------------------------------ tree identity


def tree_hash(snap):
    """A single hash of every candidate file and its content (from state.snapshot)."""
    h = hashlib.sha256()
    for rel in sorted(snap):
        h.update(f"{rel}\0{snap[rel]}\n".encode())
    return h.hexdigest()

# ---------------------------------------------------------------- isolated copy


@contextlib.contextmanager
def isolated_copy(root, files):
    """Copy the candidate files to a fresh temporary directory and yield its path.
    Checks run there can't change the candidate tree. Removed afterwards."""
    tmp = tempfile.mkdtemp(prefix="receipts-isolated-")
    try:
        for rel in files:
            src = os.path.join(root, rel)
            dst = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
