"""L3A multi-agent workflow: coordinator -> specialist agents -> verifier.

Rule-based (no LLM). Every fact comes from the MCP Evidence Gateway; the customer message only
routes the investigation. Each agent calls only the tools of its own domain and every evidence it
uses is logged as ``tool_result_consumed``; the coordinator logs ``task_assigned``, agents log
``handoff``, the policy agent logs ``policy_decided`` and the verifier ``verification_completed``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .rules import (
    captured,
    captured_total,
    classify_claim,
    delivery_conflict,
    detect_duplicate,
    freight_total,
    is_late,
    items_total,
    late_responsibility,
    latest_shipping_limit,
    money,
    payment_verdict,
)
from .trace import TraceWriter

CONFIDENT = 0.9
RESOLVED_CONFLICT = 0.85
INSUFFICIENT = 0.3
DEGRADED = 0.2

# Issue -> policy topic consulted by the policy agent (docs/GUIDE.md, section 2).
POLICY_TOPIC = {
    "canceled_order_paid": "refund", "unavailable_order_paid": "refund",
    "late_delivery_seller": "late_delivery", "late_delivery_logistics": "late_delivery",
    "unsupported_claim": None,  # depends on the claim: late_delivery or payments
    "valid_split_payment": "payments", "payment_mismatch": "payments",
    "duplicate_charge": "payments", "refund_pending": "refund_sla",
    "refund_failed": "refund_sla",
}
# Policy key that must be present for the rule we apply (checked, not assumed).
POLICY_KEY = {
    "canceled_order_paid": "canceled_or_unavailable_after_payment",
    "unavailable_order_paid": "canceled_or_unavailable_after_payment",
    "late_delivery_seller": "responsibility", "late_delivery_logistics": "responsibility",
    "valid_split_payment": "split_payment", "payment_mismatch": "overcharge",
    "duplicate_charge": "duplicate_capture", "refund_pending": "pending_within_sla",
    "refund_failed": "failed_refund",
}


# --------------------------------------------------------------------------- data holders
@dataclass
class Evidence:
    """Evidence received for this case only: name -> MCP envelope."""

    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)  # tools that failed after retries

    def data(self, name: str) -> dict[str, Any]:
        envelope = self.items.get(name)
        return envelope["data"] if envelope else {}

    def ref(self, name: str) -> str | None:
        envelope = self.items.get(name)
        return envelope["evidence_ref"] if envelope else None


@dataclass
class Decision:
    primary_issue: str
    case_status: str
    confidence: float
    cause: str
    cited: list[str]
    parties: list[dict[str, Any]] = field(default_factory=list)
    refund_lines: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    entities: dict[str, list[str]] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    policy_topic: str | None = None


# --------------------------------------------------------------------------- trace helpers
class Recorder:
    def __init__(self, trace: TraceWriter, case_id: str) -> None:
        self.trace, self.case_id = trace, case_id

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.case_id, event_type="task_assigned", actor="coordinator",
                        target=agent, decision_code=code)

    def consumed(self, agent: str, tool: str, envelope: dict[str, Any]) -> None:
        self.trace.emit(case_id=self.case_id, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[envelope["evidence_ref"]],
                        attributes={"domain": envelope.get("domain")})

    def handoff(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.case_id, event_type="handoff", actor=agent,
                        target="coordinator", decision_code=code)


# --------------------------------------------------------------------------- specialists
async def _fetch(gateway: ResilientGateway, rec: Recorder, ev: Evidence, agent: str,
                 name: str, tool: str, **args: str) -> bool:
    """Non-raising tool call for secondary evidence: a failure degrades, never guesses."""
    outcome = await gateway.try_call(tool, case_id=rec.case_id, **args)
    if not outcome.ok or outcome.evidence is None:
        ev.missing.append(tool)
        return False
    ev.items[name] = outcome.evidence
    rec.consumed(agent, tool, outcome.evidence)
    return True


async def order_agent(gateway: ResilientGateway, rec: Recorder, ev: Evidence,
                      order_id: str) -> bool:
    rec.assign("order-agent", "LOOKUP_ORDER")
    # The order header is mandatory: if it stays unreachable, GatewayError reaches the CLI,
    # which writes the documented insufficient_evidence fallback for the case.
    order = await gateway.call("get_order", case_id=rec.case_id, order_id=order_id)
    ev.items["order"] = order
    rec.consumed("order-agent", "get_order", order)
    if order["data"].get("found") is False:
        rec.handoff("order-agent", "ORDER_NOT_FOUND")
        return False
    await _fetch(gateway, rec, ev, "order-agent", "items", "get_order_items", order_id=order_id)
    rec.handoff("order-agent", "ORDER_FOUND")
    return True


async def payment_agent(gateway: ResilientGateway, rec: Recorder, ev: Evidence,
                        order_id: str) -> None:
    rec.assign("payment-agent", "CHECK_PAYMENTS")
    ok = await _fetch(gateway, rec, ev, "payment-agent", "payments", "get_payments",
                      order_id=order_id)
    if not ok:
        rec.handoff("payment-agent", "PAYMENTS_UNAVAILABLE")
        return
    payments = ev.data("payments").get("payments", [])
    if detect_duplicate(payments):
        code = "DUPLICATE_CAPTURE_FOUND"
    elif "items" in ev.items:
        code = payment_verdict(payments, items_total(ev.data("items").get("items", [])))[0]
        code = f"CAPTURES_{code.upper()}"
    else:
        code = "CAPTURES_RECEIVED"
    rec.handoff("payment-agent", code)


async def refund_agent(gateway: ResilientGateway, rec: Recorder, ev: Evidence,
                       order_id: str) -> None:
    rec.assign("refund-agent", "CHECK_REFUNDS")
    ok = await _fetch(gateway, rec, ev, "refund-agent", "refunds", "get_refunds",
                      order_id=order_id)
    if not ok:
        rec.handoff("refund-agent", "REFUNDS_UNAVAILABLE")
        return
    statuses = sorted({r.get("status", "unknown") for r in ev.data("refunds").get("refunds", [])})
    rec.handoff("refund-agent", "REFUND_" + ("_".join(statuses).upper() or "NONE"))


async def shipment_agent(gateway: ResilientGateway, rec: Recorder, ev: Evidence,
                         order_id: str) -> None:
    rec.assign("shipment-agent", "CHECK_SHIPMENT")
    ok = await _fetch(gateway, rec, ev, "shipment-agent", "shipment", "get_shipment",
                      order_id=order_id)
    if not ok:
        rec.handoff("shipment-agent", "SHIPMENT_UNAVAILABLE")
        return
    shipment = ev.data("shipment")
    late = is_late(shipment.get("delivered_at"), shipment.get("estimated_delivery_date"))
    code = {True: "DELIVERED_LATE", False: "DELIVERED_ON_TIME", None: "NOT_DELIVERED"}[late]
    if shipment.get("found") is False:
        code = "SHIPMENT_NOT_FOUND"
    rec.handoff("shipment-agent", code)


async def policy_agent(gateway: ResilientGateway, rec: Recorder, ev: Evidence,
                       topic: str, key: str | None) -> bool:
    """Fetch the policy for ``topic`` and confirm the rule ``key`` we apply is in it."""
    rec.assign("policy-agent", f"GET_POLICY_{topic.upper()}")
    name = f"policy:{topic}"
    ok = name in ev.items or await _fetch(gateway, rec, ev, "policy-agent", name, "get_policy",
                                          topic=topic)
    if not ok:
        rec.handoff("policy-agent", "POLICY_UNAVAILABLE")
        return False
    found = key is None or key in ev.data(name)
    rec.trace.emit(case_id=rec.case_id, event_type="policy_decided", actor="policy-agent",
                   decision_code=(f"APPLY_{key.upper()}" if key else f"APPLY_{topic.upper()}")
                   if found else "POLICY_RULE_MISSING",
                   evidence_refs=[ev.ref(name)])  # type: ignore[list-item]
    rec.handoff("policy-agent", "POLICY_APPLIED" if found else "POLICY_RULE_MISSING")
    return found


# --------------------------------------------------------------------------- decision
def _insufficient(cause: str, cited: list[str], confidence: float = INSUFFICIENT) -> Decision:
    return Decision("insufficient_evidence", "needs_investigation", confidence, cause, cited,
                    parties=[{"party_type": "unknown", "party_id": None}],
                    actions=["ESCALATE_TO_MANUAL_REVIEW"])


def decide(ev: Evidence, topic: str, order_id: str) -> Decision:
    """Coordinator's evidence-based conclusion. This is where primary_issue is decided."""
    order = ev.data("order")
    if order.get("found") is False:
        return _insufficient("ORDER_NOT_FOUND", ["order"])
    status = str(order.get("order_status", "")).lower()
    items = ev.data("items").get("items", [])
    payments = ev.data("payments").get("payments", [])
    refunds = ev.data("refunds").get("refunds", [])
    pay_refs = [p["payment_reference"] for p in captured(payments)]
    item_ids = [i["item_id"] for i in items]

    # 1. A refund already exists: its status decides (policy refund_sla).
    if refunds:
        failed = [r for r in refunds if str(r.get("status")).lower() == "failed"]
        entities = {"order_ids": [order_id],
                    "payment_references": sorted({r["payment_reference"] for r in refunds
                                                  if r.get("payment_reference")})}
        if failed:
            lines = [{"reason_code": "REFUND_REISSUE", "amount_brl": money(r["amount"]),
                      "entity_id": r["refund_id"]} for r in failed]
            return Decision("refund_failed", "action_required", CONFIDENT,
                            "REFUND_FAILED_AT_PAYMENT_PROVIDER", ["refunds"],
                            parties=[{"party_type": "payment_provider", "party_id": None}],
                            refund_lines=lines, actions=["REISSUE_REFUND"], entities=entities)
        return Decision("refund_pending", "no_action", CONFIDENT, "REFUND_WITHIN_SLA",
                        ["refunds"], actions=["INFORM_CUSTOMER_REFUND_ETA"], entities=entities)

    # 2. Paid but the order cannot be fulfilled (policy refund: refund all captured).
    if status in {"canceled", "unavailable"}:
        if "payments" not in ev.items:
            return _insufficient("PAYMENTS_UNAVAILABLE", ["order"], DEGRADED)
        total = captured_total(payments)
        if total <= 0:
            return Decision("unsupported_claim", "no_action", CONFIDENT, "NO_CAPTURE_FOUND",
                            ["order", "payments"], actions=["INFORM_CUSTOMER_NO_ISSUE_FOUND"],
                            entities={"order_ids": [order_id]})
        issue = "canceled_order_paid" if status == "canceled" else "unavailable_order_paid"
        cited = ["order", "payments"] + (["items"] if status == "unavailable" else [])
        return Decision(issue, "action_required", CONFIDENT,
                        "CANCELED_ORDER_CAPTURED" if status == "canceled"
                        else "UNAVAILABLE_ITEM_CAPTURED", cited,
                        parties=[{"party_type": "platform", "party_id": None}],
                        refund_lines=[{"reason_code": "FULL_REFUND_CAPTURED_AMOUNT",
                                       "amount_brl": total, "entity_id": order_id}],
                        actions=["REFUND_FULL_CAPTURED_AMOUNT"],
                        entities={"order_ids": [order_id], "item_ids": item_ids,
                                  "payment_references": pay_refs})

    # 3. Delivery claims: carrier tracking decides (policies late_delivery + data_sources).
    if topic in {"late", "not_received"}:
        return _decide_delivery(ev, topic, order_id)

    # 4. Payment claims: compare captures with items price + freight (policy payments).
    if "payments" not in ev.items or "items" not in ev.items:
        return _insufficient("PAYMENT_EVIDENCE_UNAVAILABLE", ["order"], DEGRADED)
    duplicates = detect_duplicate(payments)
    entities = {"order_ids": [order_id], "item_ids": item_ids, "payment_references": pay_refs}
    if duplicates:
        lines = [{"reason_code": "DUPLICATE_CAPTURE", "amount_brl": money(p["payment_value"]),
                  "entity_id": p["payment_reference"]} for p in duplicates]
        return Decision("duplicate_charge", "action_required", CONFIDENT, "DUPLICATE_CAPTURE",
                        ["payments"],
                        parties=[{"party_type": "payment_provider", "party_id": None}],
                        refund_lines=lines, actions=["REFUND_DUPLICATE_CAPTURE"],
                        entities={**entities, "payment_references": sorted(
                            {p["payment_reference"] for p in duplicates}
                            | {p["payment_reference"] for p in captured(payments)})})
    verdict, difference = payment_verdict(payments, items_total(items))
    if verdict == "overcharge":
        target = pay_refs[0] if len(pay_refs) == 1 else order_id
        return Decision("payment_mismatch", "action_required", CONFIDENT,
                        "CAPTURED_ABOVE_ITEMS_PLUS_FREIGHT", ["payments", "items"],
                        parties=[{"party_type": "platform", "party_id": None}],
                        refund_lines=[{"reason_code": "OVERCHARGE_DIFFERENCE",
                                       "amount_brl": difference, "entity_id": target}],
                        actions=["REFUND_OVERCHARGE_DIFFERENCE"], entities=entities)
    if verdict == "split":
        return Decision("valid_split_payment", "no_action", CONFIDENT,
                        "SPLIT_PAYMENT_MATCHES_ORDER_TOTAL", ["payments", "items"],
                        actions=["INFORM_CUSTOMER_NO_ISSUE_FOUND"], entities=entities)
    if verdict == "match":
        return Decision("unsupported_claim", "no_action", RESOLVED_CONFLICT,
                        "CAPTURE_MATCHES_ORDER_TOTAL", ["payments", "items"],
                        actions=["INFORM_CUSTOMER_NO_ISSUE_FOUND"], entities=entities)
    return _insufficient(f"PAYMENT_{verdict.upper()}", ["order", "payments", "items"])


def selected_delivery_source(ev: Evidence) -> str | None:
    """Read the data_sources policy: which source is authoritative for the delivery date."""
    rule = str(ev.data("policy:data_sources").get("delivery_date", "")).lower()
    if not rule:
        return None
    head = rule.split("authoritative")[0]
    if "shipment" in head or "carrier" in head or "tracking" in head:
        return "shipment"
    return "order" if "order" in head else None


def _decide_delivery(ev: Evidence, topic: str, order_id: str) -> Decision:
    if "shipment" not in ev.items:
        return _insufficient("SHIPMENT_UNAVAILABLE", ["order"], DEGRADED)
    order, shipment = ev.data("order"), ev.data("shipment")
    if shipment.get("found") is False:
        return _insufficient("SHIPMENT_NOT_FOUND", ["order", "shipment"])
    conflicts: list[dict[str, Any]] = []
    cited = ["order", "shipment"]
    confidence = CONFIDENT
    delivered_at = shipment.get("delivered_at")
    if delivery_conflict(order, shipment):
        # The data_sources policy (fetched before deciding) says which source to trust.
        source = selected_delivery_source(ev)
        if source is None:
            return _insufficient("SOURCE_CONFLICT_UNRESOLVED", cited, DEGRADED)
        conflicts.append({"field": "delivered_at", "sources": ["order", "shipment"],
                          "selected_source": source,
                          "resolution_code": "POLICY_DATA_SOURCES_" + source.upper()})
        cited.append("policy:data_sources")
        confidence = RESOLVED_CONFLICT
        if source == "order":
            delivered_at = order.get("order_delivered_customer_date")
    entities = {"order_ids": [order_id], "shipment_ids": [shipment["shipment_id"]]}
    late = is_late(delivered_at, shipment.get("estimated_delivery_date"))
    if late is None:
        return _insufficient("DELIVERY_DATE_MISSING", cited)
    if not late or topic == "not_received":  # on time, or delivered at all
        cause = "TRACKING_SHOWS_DELIVERED" if topic == "not_received" else "DELIVERED_ON_TIME"
        return Decision("unsupported_claim", "no_action", confidence, cause, cited,
                        actions=["INFORM_CUSTOMER_NO_ISSUE_FOUND"], entities=entities,
                        conflicts=conflicts, policy_topic="late_delivery")
    if "items" not in ev.items:
        return _insufficient("ITEMS_UNAVAILABLE", cited, DEGRADED)
    items = ev.data("items").get("items", [])
    limit = latest_shipping_limit(items) or shipment.get("shipping_limit_date")
    party = late_responsibility(shipment.get("handed_to_carrier_at"), limit)
    if party is None:
        return _insufficient("HANDOVER_TIME_MISSING", cited)
    sellers = sorted({i["seller_id"] for i in items if i.get("seller_id")})
    entities.update(item_ids=[i["item_id"] for i in items])
    if party == "seller":
        issue, cause = "late_delivery_seller", "SELLER_LATE_HANDOVER_TO_CARRIER"
        parties = [{"party_type": "seller", "party_id": s} for s in sellers]
        entities["seller_ids"] = sellers
    else:
        issue, cause = "late_delivery_logistics", "CARRIER_DELIVERED_AFTER_ESTIMATE"
        parties = [{"party_type": "logistics_provider", "party_id": shipment.get("carrier_id")}]
    return Decision(issue, "action_required", confidence, cause, cited + ["items"],
                    parties=parties,
                    refund_lines=[{"reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                                   "amount_brl": freight_total(items), "entity_id": order_id}],
                    actions=["REFUND_FREIGHT"], entities=entities, conflicts=conflicts)


# --------------------------------------------------------------------------- verifier
def build_output(case_id: str, d: Decision, ev: Evidence) -> dict[str, Any]:
    refs = [ev.ref(name) for name in dict.fromkeys(d.cited) if ev.ref(name)]
    lines = [{**line, "amount_brl": money(line["amount_brl"])} for line in d.refund_lines]
    entity_keys = ("order_ids", "item_ids", "seller_ids", "payment_references", "shipment_ids")
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {"primary_issue": d.primary_issue, "case_status": d.case_status,
                       "confidence": d.confidence},
        "affected_entities": {k: list(dict.fromkeys(d.entities.get(k, [])))[:20]
                              for k in entity_keys},
        "root_cause_analysis": {"ranked_causes": [{"cause_code": d.cause, "rank": 1}],
                                "responsible_parties": d.parties[:5]},
        "evidence_refs": refs,
        "data_conflicts": d.conflicts,
        "financial_resolution": {"currency": "BRL",
                                 "recommended_refund_brl": money(sum(x["amount_brl"]
                                                                     for x in lines)),
                                 "refund_lines": lines},
        "resolution_actions": list(dict.fromkeys(d.actions)),
    }


def verify(output: dict[str, Any], ev: Evidence) -> list[str]:
    """Invariants checked before finalizing; returns the list of violations."""
    problems = []
    fin = output["financial_resolution"]
    status = output["assessment"]["case_status"]
    issue = output["assessment"]["primary_issue"]
    confidence = output["assessment"]["confidence"]
    received = {envelope["evidence_ref"] for envelope in ev.items.values()}
    if money(sum(x["amount_brl"] for x in fin["refund_lines"])) != fin["recommended_refund_brl"]:
        problems.append("REFUND_TOTAL_MISMATCH")
    if not set(output["evidence_refs"]) <= received:
        problems.append("REF_NOT_RECEIVED_IN_CASE")
    if not output["evidence_refs"]:
        problems.append("NO_EVIDENCE_CITED")
    if status == "action_required" and not output["resolution_actions"]:
        problems.append("ACTION_REQUIRED_WITHOUT_ACTION")
    if status != "action_required" and fin["recommended_refund_brl"] > 0:
        problems.append("REFUND_WITHOUT_ACTION_STATUS")
    if issue == "insufficient_evidence" and (confidence > 0.5 or fin["recommended_refund_brl"]):
        problems.append("INSUFFICIENT_EVIDENCE_TOO_CONFIDENT")
    if not 0 <= confidence <= 1:
        problems.append("CONFIDENCE_OUT_OF_RANGE")
    order = ev.data("order")
    for order_id in output["affected_entities"]["order_ids"]:
        if order.get("order_id") != order_id:
            problems.append("ENTITY_NOT_IN_EVIDENCE")
    known_pays = {p.get("payment_reference") for p in ev.data("payments").get("payments", [])}
    known_pays |= {r.get("payment_reference") for r in ev.data("refunds").get("refunds", [])}
    if not set(output["affected_entities"]["payment_references"]) <= known_pays:
        problems.append("PAYMENT_REFERENCE_NOT_IN_EVIDENCE")
    return problems


# --------------------------------------------------------------------------- coordinator
async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    case_id = case["case_id"]
    rec = Recorder(trace, case_id)
    ev = Evidence()
    topic = classify_claim(case.get("customer_message", ""))
    order_ids = case.get("referenced_order_ids") or []

    if not order_ids:
        decision = _insufficient("NO_ORDER_REFERENCED", [])
    else:
        order_id = order_ids[0]
        if await order_agent(gateway, rec, ev, order_id):
            status = str(ev.data("order").get("order_status", "")).lower()
            # Route by the claim topic AND the order state (claims are hints, not facts).
            if topic in {"refund", "canceled", "unavailable", "general"} or status in {
                    "canceled", "unavailable"}:
                await refund_agent(gateway, rec, ev, order_id)
            delivery_claim = topic in {"late", "not_received"} and status not in {
                "canceled", "unavailable"}
            if not delivery_claim:
                await payment_agent(gateway, rec, ev, order_id)
            if delivery_claim or (topic == "general" and status not in {
                    "canceled", "unavailable"}):
                await shipment_agent(gateway, rec, ev, order_id)
                shipment = ev.data("shipment")
                if shipment and delivery_conflict(ev.data("order"), shipment):
                    await policy_agent(gateway, rec, ev, "data_sources", "delivery_date")
        decision = decide(ev, topic, order_id)
        topic_for_policy = POLICY_TOPIC.get(decision.primary_issue) or decision.policy_topic
        if decision.primary_issue == "unsupported_claim" and topic_for_policy is None:
            topic_for_policy = "payments"
        if topic_for_policy:
            ok = await policy_agent(gateway, rec, ev, topic_for_policy,
                                    POLICY_KEY.get(decision.primary_issue))
            if ok:
                decision.cited.append(f"policy:{topic_for_policy}")
            else:
                decision = _insufficient("POLICY_UNAVAILABLE", decision.cited, DEGRADED)

    output = build_output(case_id, decision, ev)
    rec.assign("verifier", "VERIFY_DRAFT")
    problems = verify(output, ev)
    if problems:
        # Downgrade instead of "fixing": keep only refs actually received in this case.
        downgraded = _insufficient(problems[0], ["order"] if "order" in ev.items else [],
                                   DEGRADED)
        output = build_output(case_id, downgraded, ev)
    code = "PASS" if not problems else f"DOWNGRADED_{problems[0]}"
    if ev.missing:
        code = f"{code}_MISSING_{len(ev.missing)}_TOOLS"[:80]
    trace.emit(case_id=case_id, event_type="verification_completed", actor="verifier",
               decision_code=code, evidence_refs=output["evidence_refs"] or None,
               attributes={"primary_issue": output["assessment"]["primary_issue"],
                           "missing_tools": len(ev.missing)})
    rec.handoff("verifier", code)
    return output
