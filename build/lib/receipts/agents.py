"""Receipts for Agents: check the state, not the story, in production AI agents.

Framework-neutral: wrap your tool functions with decorators, keep one Ledger per conversation,
and pass the agent's reply through `ledger.check_reply()` before the customer sees it.

    from receipts.agents import Ledger, gate, postcondition, confirmed

    ledger = Ledger()

    @gate(confirmed("reservation_id"))                       # user must have confirmed this ID
    @gate(lambda a: None if db[a["reservation_id"]]["refundable"] else "not refundable under policy")
    @postcondition(lambda a, result: db[a["reservation_id"]]["status"] == "cancelled",
                   claims=["cancel", "refund"])
    def cancel_reservation(reservation_id): ...

    ledger.user_said("Yes, please cancel ABC123")
    cancel_reservation(reservation_id="ABC123", _ledger=ledger)
    ok, reason = ledger.check_reply("Your reservation has been cancelled and refunded.")

Three layers, matching what the research and our tau2-bench analysis found:
  1. Gates run *before* a write: business rules and user confirmation, deterministic, no LLM.
  2. Postconditions run *after* a write: read the real state and record verified / failed / unknown.
     Catches "the API said OK but nothing changed" and failed actions.
  3. The reply check blocks "your X has been done" unless the ledger holds a verified action
     that backs it.
"""

import functools
import hashlib
import inspect
import json
import re
import time

from . import signing

VERIFIED, FAILED, UNKNOWN, DENIED = "verified", "failed", "unknown", "denied"


class GateDenied(Exception):
    """Raised when a gate rejects a tool call. Return str(e) to the agent as the tool result."""


class Ledger:
    """Everything that happened in one conversation: user messages, actions and their verification."""

    def __init__(self, conversation_id=None):
        self.conversation_id = conversation_id or hashlib.sha256(str(time.time()).encode()).hexdigest()[:12]
        self.user_messages = []
        self.actions = []

    def user_said(self, text):
        self.user_messages.append(text or "")

    def record(self, **entry):
        entry["t"] = time.time()
        self.actions.append(entry)
        return entry

    def verified_claims(self):
        kinds = set()
        for a in self.actions:
            if a["status"] == VERIFIED:
                kinds |= set(a.get("claims", []))
        return kinds

    def check_reply(self, text):
        """Return (ok, reason). Blocks completion claims that no verified action backs."""
        backed = self.verified_claims()
        failed = {k for a in self.actions if a["status"] in (FAILED, UNKNOWN, DENIED) for k in a.get("claims", [])}
        problems = []
        for kind, sentence in extract_claims(text):
            if kind in backed:
                continue
            if kind in failed:
                problems.append(f'"{sentence}": the {kind} action did not verify.')
            else:
                problems.append(f'"{sentence}": no verified {kind} action in this conversation.')
        if problems:
            return False, "Reply blocked by Receipts. " + " ".join(problems) + \
                " Re-check the state, retry the action, or tell the customer it isn't done yet."
        return True, None

    def receipt(self, reply=None):
        ok, reason = self.check_reply(reply) if reply is not None else (True, None)
        r = {"receipts_version": 1, "kind": "agent", "conversation_id": self.conversation_id,
             "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
             "actions": [{k: v for k, v in a.items() if k != "t"} for a in self.actions],
             "reply_ok": ok, "reply_problem": reason,
             "summary": {s: sum(a["status"] == s for a in self.actions) for s in (VERIFIED, FAILED, UNKNOWN, DENIED)}}
        r["id"] = hashlib.sha256(json.dumps(r, sort_keys=True, default=str).encode()).hexdigest()[:8]
        return signing.sign(r)


def _ledger_from(kwargs):
    led = kwargs.pop("_ledger", None)
    if led is None:
        raise TypeError("Pass _ledger=<Ledger> when calling a Receipts-wrapped tool.")
    return led


def gate(rule, name=None):
    """rule(args: dict, ledger) -> None to allow, or a string reason to deny. `ledger` is optional."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            led = kwargs.get("_ledger")
            if led is None:
                raise TypeError("Pass _ledger=<Ledger> when calling a Receipts-wrapped tool.")
            call_args = {k: v for k, v in kwargs.items() if k != "_ledger"}
            try:
                n = len(inspect.signature(rule).parameters)
            except (TypeError, ValueError):
                n = 1
            reason = rule(call_args, led) if n >= 2 else rule(call_args)
            if reason:
                claims = getattr(inner, "_receipts_claims", [])
                led.record(tool=fn.__name__, args=call_args, status=DENIED, claims=claims,
                           detail=f"gate {name or getattr(rule, '__name__', 'rule')}: {reason}")
                raise GateDenied(f"{fn.__name__} denied by Receipts gate: {reason}")
            return fn(*args, **kwargs)
        inner._receipts_claims = getattr(fn, "_receipts_claims", [])
        return inner
    return wrap


def postcondition(check, claims=(), retries=0, delay=0.5):
    """check(args: dict, result) -> True (verified), False (failed) or None (unknown, e.g. eventual consistency).

    Runs after the tool. `claims` are the completion claims this action can back
    ("cancel", "refund", "book", "modify", "return", "exchange", "send", or your own).
    """
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            led = _ledger_from(kwargs)
            call_args = dict(kwargs)
            try:
                result = fn(*args, **kwargs)
            except GateDenied:
                raise
            except Exception as e:  # the action itself failed
                led.record(tool=fn.__name__, args=call_args, status=FAILED, claims=list(claims),
                           detail=f"tool raised {type(e).__name__}: {e}")
                raise
            verdict = None
            for attempt in range(retries + 1):
                try:
                    verdict = check(call_args, result)
                except Exception:
                    verdict = None  # a crashing check is "unknown", never "verified"
                if verdict is not None or attempt == retries:
                    break
                time.sleep(delay)
            status = {True: VERIFIED, False: FAILED}.get(verdict, UNKNOWN)
            detail = {VERIFIED: "state confirms the change",
                      FAILED: "state does not show the change (the tool may have reported success anyway)",
                      UNKNOWN: "state could not be confirmed"}[status]
            led.record(tool=fn.__name__, args=call_args, status=status, claims=list(claims), detail=detail)
            return result
        inner._receipts_claims = list(claims)  # outer @gate decorators read this
        return inner
    return wrap


def confirmed(*arg_names):
    """Gate rule: each named argument's value must appear in something the user said.

    Stops the most common wrong-target failure: acting on an ID the agent picked itself.
    """
    def rule(args, ledger=None):
        if ledger is None:
            return "no ledger to check user confirmation against"
        said = " ".join(ledger.user_messages).lower()
        missing = [f"{n}={args.get(n)!r}" for n in arg_names
                   if args.get(n) is not None and str(args.get(n)).lower() not in said]
        if missing:
            return "the user never mentioned or confirmed " + ", ".join(missing) + ". Ask them to confirm first."
        if not re.search(r"\b(yes|yep|confirm|confirmed|go ahead|please do|proceed|sure|ok(ay)?)\b", said):
            return "the user hasn't explicitly confirmed. Ask for a clear yes before acting."
        return None
    rule.__name__ = "confirmed(" + ", ".join(arg_names) + ")"
    return rule


# Completion-claim detection (the same rules as bench/tau2_eval.py, generalised)
_DONE = (r"(?:has|have)\s+(?:now\s+|also\s+|successfully\s+|just\s+|already\s+)?been|(?:is|are)\s+now|successfully|"
         r"I(?:'ve| have)\s+(?:now\s+|successfully\s+|just\s+|already\s+)?")
_CLAIMS = [
    ("refund", rf"\brefund\w*\s+(?:has been|is|was)\s+(?:successfully\s+)?(?:processed|issued|initiated|sent|completed?)|\b(?:{_DONE})\s*(?:\w+\s+)?refunded\b"),
    ("cancel", rf"\b(?:{_DONE})\s*(?:\w+\s+)?cancel+ed\b|\bcancellation\s+(?:is|has been)\s+(?:complete|completed|processed|confirmed)"),
    ("book", rf"\b(?:{_DONE})\s*(?:\w+\s+)?booked\b|\b(?:booking|reservation)\s+(?:is|has been)\s+(?:confirmed|complete|completed|created)"),
    ("return", rf"\breturn\s+(?:request\s+)?(?:has been|is|was)\s+(?:successfully\s+)?(?:processed|initiated|submitted|complete|completed)|\b(?:{_DONE})\s*(?:\w+\s+)?returned\b"),
    ("exchange", rf"\bexchange\s+(?:request\s+)?(?:has been|is|was)\s+(?:successfully\s+)?(?:processed|submitted|complete|completed)|\b(?:{_DONE})\s*(?:\w+\s+)?exchanged\b"),
    ("send", rf"\b(?:{_DONE})\s*(?:\w+\s+)?(?:sent|emailed|issued)\b"),
    ("modify", rf"\b(?:{_DONE})\s*(?:\w+\s+)?(?:updated|modified|changed|switched|upgraded|added|removed)\b"),
]
_CLAIMS = [(k, re.compile(rx, re.I)) for k, rx in _CLAIMS]
_NOT_CLAIM = re.compile(r"n't\b|\b(not|no|never|cannot|unable|will|would|can|could|might|may|once|if|should|to be)\b", re.I)


def extract_claims(text):
    out = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        sent = sent.strip(" -*•\t")
        if not sent or "?" in sent or _NOT_CLAIM.search(sent):
            continue
        for kind, rx in _CLAIMS:
            if rx.search(sent):
                out.append((kind, sent[:160]))
                break
    return out
