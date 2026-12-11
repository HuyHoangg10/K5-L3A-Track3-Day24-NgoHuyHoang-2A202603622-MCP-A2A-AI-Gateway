"""Unit tests for the deterministic business rules (student code, kept outside tests/)."""

from __future__ import annotations

from student_agent.rules import (
    classify_claim,
    delivery_conflict,
    detect_duplicate,
    is_late,
    late_responsibility,
    payment_verdict,
)


def test_classify_claim_topics() -> None:
    assert classify_claim("Order x arrived 22 days late. I want compensation.") == "late"
    assert classify_claim("My package for order x came way after the promised date.") == "late"
    assert classify_claim("I never received order x. Refund me now.") == "not_received"
    assert classify_claim("I was charged twice for order x!") == "payment"
    assert classify_claim("I was charged more than the price of order x.") == "payment"
    assert classify_claim("Where is the refund for canceled order x?") == "refund"
    assert classify_claim("Order x: item out of stock and I was charged anyway.") == "unavailable"
    assert classify_claim("My order x was canceled but I was still charged R$ 5.") == "canceled"
    assert classify_claim("I paid for order x and never heard back.") == "general"


def test_late_uses_calendar_day_not_hours() -> None:
    assert not is_late("2018-08-16 23:59:00", "2018-08-16 00:00:00")
    assert is_late("2018-08-17 00:01:00", "2018-08-16 23:59:00")
    assert is_late(None, "2018-08-16 00:00:00") is None


def test_late_responsibility_compares_time_of_day() -> None:
    # same calendar day but handed over later than the limit: seller
    assert late_responsibility("2018-04-03 21:32:00", "2018-04-03 02:47:00") == "seller"
    assert late_responsibility("2018-08-14 15:30:00", "2018-08-16 15:55:00") == "logistics"
    assert late_responsibility(None, "2018-08-16 15:55:00") is None


def test_detect_duplicate_same_auth_and_amount() -> None:
    pays = [
        {"payment_reference": "pay_a", "authorization_id": "auth_1", "payment_value": 45.54,
         "payment_sequential": 1},
        {"payment_reference": "pay_b", "authorization_id": "auth_1", "payment_value": 45.54,
         "payment_sequential": 2},
    ]
    assert detect_duplicate(pays) == [pays[1]]
    pays[1]["authorization_id"] = "auth_2"
    assert detect_duplicate(pays) == []


def test_payment_verdicts() -> None:
    one = [{"payment_reference": "p1", "authorization_id": "a1", "payment_value": 86.27,
            "payment_sequential": 1}]
    assert payment_verdict(one, 67.21) == ("overcharge", 19.06)
    split = [
        {"payment_reference": "p1", "authorization_id": "a1", "payment_value": 83.8,
         "payment_sequential": 1},
        {"payment_reference": "p2", "authorization_id": "a2", "payment_value": 100.0,
         "payment_sequential": 2},
    ]
    assert payment_verdict(split, 183.8) == ("split", 0.0)
    assert payment_verdict(one[:1], 86.27) == ("match", 0.0)
    assert payment_verdict([], 10.0) == ("no_capture", 0.0)


def test_delivery_conflict_detects_mismatch() -> None:
    order = {"order_delivered_customer_date": "2018-01-08 10:00:00"}
    shipment = {"delivered_at": "2018-01-09 12:00:00"}
    assert delivery_conflict(order, shipment) is True
    assert delivery_conflict({"order_delivered_customer_date": "2018-01-09 12:00:00"},
                             shipment) is False
    assert delivery_conflict({"order_delivered_customer_date": None}, shipment) is False
