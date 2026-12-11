"""Deterministic business rules used by the specialist agents.

Pure functions over evidence data returned by the MCP gateway. The customer message is only used
to decide WHICH question to investigate (claim topic); every conclusion comes from evidence.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
MONEY_TOLERANCE = 0.01

# Ordered: the first matching topic wins. Keyword rules, no LLM.
_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("refund", re.compile(r"\brefund\b.*\bcancel|\bcancel\w*\b.*\b(refund|money is still gone)|"
                          r"where is the refund", re.I)),
    ("canceled", re.compile(r"\bcancel", re.I)),
    ("unavailable", re.compile(r"out of stock|unavailable", re.I)),
    ("not_received", re.compile(r"never received|not received|didn'?t receive", re.I)),
    ("late", re.compile(r"\blate\b|after the promised|delay", re.I)),
    ("payment", re.compile(r"charge|payment|amount taken|paid more|statement", re.I)),
)


def classify_claim(message: str) -> str:
    """Topic of the customer's claim: a hint for routing, never a fact."""
    for topic, pattern in _CLAIM_PATTERNS:
        if pattern.search(message or ""):
            # "canceled ... still charged R$" is a canceled-order claim, not a refund claim.
            if topic == "refund" and re.search(r"still charged", message, re.I):
                return "canceled"
            return topic
    return "general"


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value[:19], TIME_FORMAT)
    except ValueError:
        return None


def is_late(delivered_at: str | None, estimated: str | None) -> bool | None:
    """Late by calendar day (policy late_delivery). None when a date is missing."""
    delivered, due = parse_time(delivered_at), parse_time(estimated)
    if delivered is None or due is None:
        return None
    return delivered.date() > due.date()


def late_responsibility(handed_at: str | None, shipping_limit: str | None) -> str | None:
    """'seller' when handed to the carrier after the latest shipping limit (date AND time)."""
    handed, limit = parse_time(handed_at), parse_time(shipping_limit)
    if handed is None or limit is None:
        return None
    return "seller" if handed > limit else "logistics"


def latest_shipping_limit(items: list[dict[str, Any]]) -> str | None:
    limits = [(parse_time(i.get("shipping_limit_date")), i.get("shipping_limit_date"))
              for i in items]
    limits = [pair for pair in limits if pair[0] is not None]
    return max(limits)[1] if limits else None


def money(value: float) -> float:
    return round(float(value) + 1e-9, 2)


def items_total(items: list[dict[str, Any]]) -> float:
    return money(sum(float(i.get("price", 0)) + float(i.get("freight_value", 0)) for i in items))


def freight_total(items: list[dict[str, Any]]) -> float:
    return money(sum(float(i.get("freight_value", 0)) for i in items))


def captured(payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for p in payments if str(p.get("status", "captured")).lower() == "captured"]


def captured_total(payments: list[dict[str, Any]]) -> float:
    return money(sum(float(p.get("payment_value", 0)) for p in captured(payments)))


def detect_duplicate(payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Captures repeating an earlier (authorization_id, amount): the duplicates to refund."""
    seen: set[tuple[str, float]] = set()
    duplicates = []
    ordered = sorted(captured(payments), key=lambda p: p.get("payment_sequential", 0))
    for payment in ordered:
        key = (str(payment.get("authorization_id")), money(payment.get("payment_value", 0)))
        if payment.get("authorization_id") and key in seen:
            duplicates.append(payment)
        seen.add(key)
    return duplicates


def payment_verdict(payments: list[dict[str, Any]], expected_total: float) -> tuple[str, float]:
    """Compare captures with items price + freight (policy payments).

    Returns (verdict, amount): overcharge + difference, split (several captures summing to
    the expected total), match (one capture equal), undercharge, or no_capture.
    """
    captures = captured(payments)
    if not captures:
        return "no_capture", 0.0
    total = captured_total(captures)
    difference = money(total - expected_total)
    if difference > MONEY_TOLERANCE:
        return "overcharge", difference
    if difference < -MONEY_TOLERANCE:
        return "undercharge", 0.0
    return ("split" if len(captures) > 1 else "match"), 0.0


def delivery_conflict(order: dict[str, Any], shipment: dict[str, Any]) -> bool:
    """Order record and carrier tracking disagree on the delivery timestamp."""
    a = parse_time(order.get("order_delivered_customer_date"))
    b = parse_time(shipment.get("delivered_at"))
    return a is not None and b is not None and a != b
