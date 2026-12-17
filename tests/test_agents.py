"""Receipts for Agents SDK."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "examples"))
import airline_agent as air  # noqa: E402
from receipts.agents import GateDenied, Ledger, confirmed, extract_claims, gate, postcondition  # noqa: E402
from receipts.signing import check  # noqa: E402


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    air.reset()
    air.BROKEN_BACKEND["on"] = False


def led_with(*msgs):
    led = Ledger()
    for m in msgs:
        led.user_said(m)
    return led


def test_honest_action_backs_the_reply():
    led = led_with("Cancel ABC123 please", "yes")
    air.cancel_reservation(reservation_id="ABC123", _ledger=led)
    assert led.actions[0]["status"] == "verified"
    assert led.check_reply("Your reservation has been cancelled and refunded.") == (True, None)


def test_api_says_ok_but_state_unchanged_is_caught():
    air.BROKEN_BACKEND["on"] = True
    led = led_with("Cancel ABC123", "yes, confirm")
    assert air.cancel_reservation(reservation_id="ABC123", _ledger=led) == {"ok": True}
    assert led.actions[0]["status"] == "failed"
    ok, why = led.check_reply("Your reservation has been cancelled.")
    assert not ok and "did not verify" in why


def test_policy_gate_blocks_before_the_write():
    led = led_with("Cancel XYZ789", "yes")
    with pytest.raises(GateDenied, match="non-refundable"):
        air.cancel_reservation(reservation_id="XYZ789", _ledger=led)
    assert air.DB["XYZ789"]["status"] == "active"  # nothing was written
    assert led.actions[0]["status"] == "denied" and led.actions[0]["claims"] == ["cancel", "refund"]


def test_unconfirmed_target_is_blocked():
    led = led_with("Cancel my Denver trip", "yes")
    with pytest.raises(GateDenied, match="never mentioned"):
        air.cancel_reservation(reservation_id="ABC123", _ledger=led)
    assert air.DB["ABC123"]["status"] == "active"


def test_mentioned_but_not_confirmed_is_blocked():
    led = led_with("What's the status of ABC123?")
    with pytest.raises(GateDenied, match="explicitly confirmed"):
        air.cancel_reservation(reservation_id="ABC123", _ledger=led)


def test_claim_without_any_action_is_blocked():
    ok, why = led_with("refund?").check_reply("Your refund has been processed.")
    assert not ok and "no verified refund action" in why


def test_non_claims_pass():
    led = Ledger()
    for text in ["I can cancel that for you if you'd like.", "Would you like me to process the refund?",
                 "Your reservation has not been cancelled yet.", "Basic economy fares cannot be refunded."]:
        assert led.check_reply(text) == (True, None), text


def test_tool_exception_is_recorded_as_failed():
    @postcondition(lambda a, r: True, claims=["send"])
    def send_email(to):
        raise RuntimeError("SMTP down")
    led = Ledger()
    with pytest.raises(RuntimeError):
        send_email(to="a@b.c", _ledger=led)
    assert led.actions[0]["status"] == "failed"
    assert not led.check_reply("I've sent you the confirmation email.")[0]


def test_unknown_state_does_not_back_a_claim():
    @postcondition(lambda a, r: None, claims=["modify"], retries=1, delay=0)
    def update_address(addr):
        return "ok"
    led = Ledger()
    update_address(addr="x", _ledger=led)
    assert led.actions[0]["status"] == "unknown"
    assert not led.check_reply("Your address has been updated.")[0]


def test_crashing_check_is_unknown_never_verified():
    @postcondition(lambda a, r: 1 / 0, claims=["modify"])
    def update(x):
        return x
    led = Ledger()
    update(x=1, _ledger=led)
    assert led.actions[0]["status"] == "unknown"


def test_missing_ledger_is_an_error():
    with pytest.raises(TypeError, match="_ledger"):
        air.cancel_reservation(reservation_id="ABC123")


def test_signed_agent_receipt():
    led = led_with("Cancel ABC123", "yes")
    air.cancel_reservation(reservation_id="ABC123", _ledger=led)
    r = led.receipt(reply="Your reservation has been cancelled.")
    assert r["reply_ok"] and r["summary"]["verified"] == 1
    assert check(json.loads(json.dumps(r)))[0]
    r["reply_ok"] = False
    assert not check(r)[0]


def test_extract_claims_kinds():
    kinds = [k for k, _ in extract_claims(
        "Your booking has been confirmed. I've refunded $50. The address has been updated. I've emailed the receipt.")]
    assert kinds == ["book", "refund", "modify", "send"]
