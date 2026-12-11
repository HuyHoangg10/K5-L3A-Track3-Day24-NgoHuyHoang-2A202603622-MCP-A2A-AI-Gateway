"""Exploration helper (not part of the graded workflow).

Calls the MCP Evidence Gateway for every case and dumps what each tool returns, so business
rules can be designed from evidence instead of guesses. Data comes only through MCP.
Evidence refs are dropped from the dump: they belong to this exploration run and must never be
copied into outputs.

Usage: python devtools/dump_evidence.py OUT.json
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway

ORDER_TOOLS = ("get_order", "get_order_items", "get_payments", "get_shipment", "get_refunds")
POLICY_TOPICS = ("refund", "late_delivery", "refund_sla", "payments", "data_sources")


async def main(out: Path) -> None:
    root = Path.cwd()
    settings = Settings.load(root)
    case_set = load_case_set(root)
    contracts = Contracts(root / "contracts" / "schemas")
    dump: dict[str, object] = {}
    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
        gateway = ResilientGateway(raw)
        first = case_set.case_ids[0]
        policies = {}
        for topic in POLICY_TOPICS:
            outcome = await gateway.try_call("get_policy", case_id=first, topic=topic)
            policies[topic] = outcome.evidence["data"] if outcome.ok else outcome.message
        dump["policies"] = policies
        for case_id in case_set.case_ids:
            case = case_set.cases[case_id]
            entry: dict[str, object] = {"message": case["customer_message"],
                                        "received_at": case["received_at"]}
            for order_id in case["referenced_order_ids"]:
                for tool in ORDER_TOOLS:
                    outcome = await gateway.try_call(tool, case_id=case_id, order_id=order_id)
                    entry[tool] = (
                        {"data": outcome.evidence["data"],
                         "warnings": outcome.evidence.get("warnings")}
                        if outcome.ok else {"error": outcome.message}
                    )
            dump[case_id] = entry
            gateway.forget_case(case_id)
        dump["stats"] = gateway.stats.as_dict()
    out.write_text(json.dumps(dump, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
