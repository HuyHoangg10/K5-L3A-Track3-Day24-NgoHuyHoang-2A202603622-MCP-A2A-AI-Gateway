"""Decision and trace tests for workflow.solve_case with an in-process fake gateway."""

from __future__ import annotations

import asyncio
import itertools
import json
from pathlib import Path
from typing import Any

from student_agent.contracts import Contracts
from student_agent.resilience import ResilientGateway, RetryPolicy
from student_agent.trace import TraceWriter
from student_agent.workflow import Evidence, decide, solve_case

ROOT = Path(__file__).resolve().parents[1]
OID = "o" * 32
_counter = itertools.count()


def env(domain: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": "day24-mcp-evidence-v1",
            "evidence_ref": f"ev_TEST_{next(_counter):024d}", "result_hash": "sha256:x",
            "domain": domain, "data": data}


POLICIES = {
    "refund": {"canceled_or_unavailable_after_payment": "Refund the full amount captured."},
    "late_delivery": {"responsibility": "Seller when handed after the limit."},
    "refund_sla": {"pending_within_sla": "No new refund.", "failed_refund": "Re-issue."},
    "payments": {"split_payment": "ok", "duplicate_capture": "refund dup", "overcharge": "diff"},
    "data_sources": {"delivery_date": "Carrier tracking (shipment) is authoritative over the "
                                      "order record."},
}


class FakeSource:
    def __init__(self, world: dict[str, dict[str, Any]], fail: set[str] | None = None) -> None:
        self.world, self.fail, self.calls = world, fail or set(), []

    async def list_tools(self) -> list[str]:
        return sorted(self.world)

    async def call(self, tool_name: str, *, case_id: str, **args: str) -> dict[str, Any]:
        self.calls.append(tool_name)
        if tool_name in self.fail:
            raise RuntimeError("503 service unavailable, try again")
        if tool_name == "get_policy":
            return env("policy", {"topic": args["topic"], **POLICIES[args["topic"]]})
        domain, data = self.world[tool_name]
        return env(domain, data)


def item(price: float, freight: float, limit: str = "2018-01-10 10:00:00") -> dict[str, Any]:
    return {"item_id": f"{OID}#1", "product_id": "p1", "seller_id": "s1", "price": price,
            "freight_value": freight, "shipping_limit_date": limit}


def pay(ref: str, auth: str, value: float, seq: int) -> dict[str, Any]:
    return {"payment_reference": ref, "authorization_id": auth, "payment_value": value,
            "payment_sequential": seq, "status": "captured"}


def world(status: str = "delivered", items=None, payments=None, shipment=None, refunds=None,
          order_delivered: str | None = None) -> dict[str, Any]:
    return {
        "get_order": ("order", {"order_id": OID, "order_status": status,
                                "order_delivered_customer_date": order_delivered}),
        "get_order_items": ("item", {"order_id": OID, "found": True, "items": items or []}),
        "get_payments": ("payment", {"order_id": OID, "found": True,
                                     "payments": payments or []}),
        "get_shipment": ("shipment", shipment or {"order_id": OID, "found": False}),
        "get_refunds": ("refund", {"order_id": OID, "found": True, "refunds": refunds or []}),
    }


def run(case_world: dict[str, Any], message: str, tmp_path: Path, fail: set[str] | None = None):
    contracts = Contracts(ROOT / "contracts" / "schemas")
    trace_path = tmp_path / "trace.jsonl"
    trace = TraceWriter(trace_path, contracts)
    source = FakeSource(case_world, fail)
    gateway = ResilientGateway(source, RetryPolicy(base_delay=0, max_delay=0, jitter=0))
    case = {"case_id": "CASE_T1", "referenced_order_ids": [OID], "customer_message": message}
    output = asyncio.run(solve_case(case, gateway, trace))
    contracts.validate_output(output, "test output")
    events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    return output, events


def shipment(handed: str, est: str, delivered: str) -> dict[str, Any]:
    return {"shipment_id": "shp_1", "order_id": OID, "carrier_id": "carrier_x",
            "handed_to_carrier_at": handed, "estimated_delivery_date": est,
            "delivered_at": delivered, "status": "delivered"}


def test_not_found_order_is_insufficient_evidence() -> None:
    ev = Evidence(items={"order": env("order", {"order_id": OID, "found": False})})
    decision = decide(ev, "general", OID)
    assert decision.primary_issue == "insufficient_evidence"
    assert decision.confidence <= 0.5 and decision.cited == ["order"]


def test_duplicate_charge_refunds_one_capture(tmp_path: Path) -> None:
    w = world(items=[item(40.0, 5.54)],
              payments=[pay("pay_a", "auth_1", 45.54, 1), pay("pay_b", "auth_1", 45.54, 2)])
    out, events = run(w, "I see the same charge twice for order x.", tmp_path)
    assert out["assessment"]["primary_issue"] == "duplicate_charge"
    assert out["financial_resolution"]["refund_lines"] == [
        {"reason_code": "DUPLICATE_CAPTURE", "amount_brl": 45.54, "entity_id": "pay_b"}]
    consumed = {r for e in events if e["event_type"] == "tool_result_consumed"
                for r in e["evidence_refs"]}
    assert set(out["evidence_refs"]) <= consumed
    kinds = [e["event_type"] for e in events]
    assert kinds[0] == "task_assigned" and kinds[-2] == "verification_completed"
    assert events[-2]["decision_code"] == "PASS"


def test_split_payment_is_valid(tmp_path: Path) -> None:
    w = world(items=[item(150.0, 33.8)],
              payments=[pay("pay_a", "auth_1", 83.8, 1), pay("pay_b", "auth_2", 100.0, 2)])
    out, _ = run(w, "I was charged twice for order x!", tmp_path)
    assert out["assessment"]["primary_issue"] == "valid_split_payment"
    assert out["assessment"]["case_status"] == "no_action"
    assert out["financial_resolution"]["recommended_refund_brl"] == 0


def test_overcharge_refunds_difference(tmp_path: Path) -> None:
    w = world(items=[item(60.0, 7.21)], payments=[pay("pay_a", "auth_1", 86.27, 1)])
    out, _ = run(w, "I was charged more than the price of order x.", tmp_path)
    assert out["assessment"]["primary_issue"] == "payment_mismatch"
    assert out["financial_resolution"]["recommended_refund_brl"] == 19.06


def test_canceled_paid_refunds_captured_total(tmp_path: Path) -> None:
    w = world(status="canceled", items=[item(50.0, 6.47)],
              payments=[pay("pay_a", "auth_1", 56.47, 1)])
    out, _ = run(w, "My order x was canceled but I was still charged R$ 999.", tmp_path)
    assert out["assessment"]["primary_issue"] == "canceled_order_paid"
    # amount from evidence, not from the customer's claim
    assert out["financial_resolution"]["refund_lines"][0] == {
        "reason_code": "FULL_REFUND_CAPTURED_AMOUNT", "amount_brl": 56.47, "entity_id": OID}


def test_failed_refund_reissued_and_pending_no_action(tmp_path: Path) -> None:
    failed = [{"refund_id": "rf_1", "order_id": OID, "payment_reference": "pay_a",
               "amount": 69.46, "status": "failed", "failure_reason": "issuer_declined"}]
    w = world(status="canceled", payments=[pay("pay_a", "auth_1", 69.46, 1)], refunds=failed)
    out, _ = run(w, "Where is the refund for canceled order x?", tmp_path)
    assert out["assessment"]["primary_issue"] == "refund_failed"
    assert out["financial_resolution"]["refund_lines"][0]["entity_id"] == "rf_1"
    pending = [{**failed[0], "status": "pending"}]
    w = world(status="canceled", payments=[pay("pay_a", "auth_1", 69.46, 1)], refunds=pending)
    out, _ = run(w, "Where is the refund for canceled order x?", tmp_path)
    assert out["assessment"]["primary_issue"] == "refund_pending"
    assert out["assessment"]["case_status"] == "no_action"


def test_late_seller_same_day_later_hour_with_conflict(tmp_path: Path) -> None:
    w = world(items=[item(180.0, 13.7, "2018-04-03 02:47:00")],
              shipment=shipment("2018-04-03 21:32:00", "2018-04-13 00:00:00",
                                "2018-04-18 10:00:00"),
              order_delivered="2018-04-17 09:00:00")
    out, events = run(w, "My package for order x came way after the promised date.", tmp_path)
    assert out["assessment"]["primary_issue"] == "late_delivery_seller"
    assert out["financial_resolution"]["recommended_refund_brl"] == 13.7
    assert out["data_conflicts"][0]["selected_source"] == "shipment"
    assert out["root_cause_analysis"]["responsible_parties"] == [
        {"party_type": "seller", "party_id": "s1"}]
    assert any(e.get("decision_code") == "APPLY_DELIVERY_DATE" for e in events)


def test_late_claim_but_on_time_is_unsupported(tmp_path: Path) -> None:
    w = world(items=[item(200.0, 18.37)],
              shipment=shipment("2018-05-17 14:56:00", "2018-05-23 00:00:00",
                                "2018-05-18 10:00:00"))
    out, _ = run(w, "Order x arrived more than a week late.", tmp_path)
    assert out["assessment"]["primary_issue"] == "unsupported_claim"
    assert out["financial_resolution"]["recommended_refund_brl"] == 0


def test_secondary_tool_outage_degrades_without_guessing(tmp_path: Path) -> None:
    w = world(items=[item(40.0, 5.54)], payments=[pay("pay_a", "auth_1", 45.54, 1)])
    out, events = run(w, "I see the same charge twice for order x.", tmp_path,
                      fail={"get_payments"})
    assert out["assessment"]["primary_issue"] == "insufficient_evidence"
    assert out["financial_resolution"]["recommended_refund_brl"] == 0
    assert "MISSING" in events[-2]["decision_code"]
