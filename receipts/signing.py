"""Sign receipts so a reviewer can tell a real receipt from one an agent typed out.

Uses Ed25519 when the `cryptography` package is installed (shareable public key);
otherwise HMAC-SHA256 with a local secret (verifiable only on this machine).
"""

import base64
import hashlib
import hmac
import json
import os
import stat


def _home():
    return os.environ.get("RECEIPTS_HOME", os.path.join(os.path.expanduser("~"), ".receipts"))


def _write_private(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _payload(receipt):
    body = {k: v for k, v in receipt.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def _ed25519():
    if os.environ.get("RECEIPTS_SIGNING") == "hmac":
        return None
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        return None
    path = os.path.join(_home(), "signing_ed25519.pem")
    if not os.path.exists(path):
        key = Ed25519PrivateKey.generate()
        _write_private(path, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with open(path, "rb") as fh:
        key = serialization.load_pem_private_key(fh.read(), password=None)
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, base64.b64encode(pub).decode()


def _hmac_key():
    path = os.path.join(_home(), "signing_hmac.key")
    if not os.path.exists(path):
        _write_private(path, os.urandom(32))
    with open(path, "rb") as fh:
        return fh.read()


def sign(receipt):
    data = _payload(receipt)
    ed = _ed25519()
    if ed:
        key, pub = ed
        sig = {"alg": "ed25519", "public_key": pub, "value": base64.b64encode(key.sign(data)).decode()}
    else:
        key = _hmac_key()
        sig = {"alg": "hmac-sha256", "key_id": hashlib.sha256(key).hexdigest()[:12],
               "value": hmac.new(key, data, hashlib.sha256).hexdigest()}
    receipt["signature"] = sig
    return receipt


def identity():
    """(algorithm, public identifier) of this machine's signing key, creating it if needed."""
    ed = _ed25519()
    if ed:
        return "ed25519", ed[1]
    return "hmac-sha256", hashlib.sha256(_hmac_key()).hexdigest()[:12]


def check(receipt, trusted_public_key=None):
    """Return (ok, message). The trusted key can also come from RECEIPTS_TRUSTED_KEY."""
    trusted_public_key = trusted_public_key or os.environ.get("RECEIPTS_TRUSTED_KEY") or None
    sig = receipt.get("signature")
    if not sig:
        return False, "Receipt is not signed."
    data = _payload(receipt)
    if sig["alg"] == "ed25519":
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            from cryptography.exceptions import InvalidSignature
        except ImportError:
            return False, "Install `cryptography` to check Ed25519 receipts."
        pub_b64 = trusted_public_key or sig["public_key"]
        if trusted_public_key and trusted_public_key != sig["public_key"]:
            return False, "Signed by a different key than the one you trust."
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64)).verify(base64.b64decode(sig["value"]), data)
        except (InvalidSignature, ValueError):
            return False, "Signature does not match: the receipt was altered or forged."
        note = "" if trusted_public_key else " (pass --key to pin the signer's public key)"
        return True, f"Valid Ed25519 signature from key {pub_b64[:16]}…{note}"
    if sig["alg"] == "hmac-sha256":
        key = _hmac_key()
        if hashlib.sha256(key).hexdigest()[:12] != sig.get("key_id"):
            return False, "Signed on a different machine; HMAC receipts can only be checked where they were made."
        good = hmac.compare_digest(hmac.new(key, data, hashlib.sha256).hexdigest(), sig["value"])
        return (True, "Valid HMAC signature (this machine).") if good else (
            False, "Signature does not match: the receipt was altered or forged.")
    return False, f"Unknown signature algorithm: {sig['alg']}"
