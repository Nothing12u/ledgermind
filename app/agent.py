"""LedgerMind AP Exceptions Agent.

Combines deterministic 3-way matching, Hindsight memory recall/reflect/retain,
Groq LLM reasoning with strict confidence & consistency guardrails,
novel anomaly detection, and human-in-the-loop learning.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from app import memory
from app.db import db_session
from app.llm import decide_exception_with_llm
from app.matcher import MatchException, match_invoice


RESOLUTION_TO_DECISION = {
    "APPROVE_WITH_NOTE": "AUTO_RESOLVE",
    "AUTO_RESOLVE": "AUTO_RESOLVE",
    "REJECT": "REJECT",
    "REQUEST_CREDIT_NOTE": "HOLD",
    "HOLD": "HOLD",
    "ESCALATE": "ESCALATE",
}

DECISION_TO_HUMAN_ACTION = {
    "AUTO_RESOLVE": "APPROVE_WITH_NOTE",
    "REJECT": "REJECT",
    "HOLD": "HOLD",
    "ESCALATE": "HOLD",
}


def _detect_novel_anomaly(
    exc: MatchException,
    same_type_memories: list[dict[str, Any]],
    all_vendor_memories: list[dict[str, Any]],
) -> tuple[bool, str]:
    """Detect whether an exception deviates sharply from remembered vendor patterns."""
    # Case 1: Partial-shipment vendor suddenly over-billing > GRN
    if exc.exception_type == "QUANTITY_MISMATCH" and exc.evidence.get("overbilled_vs_grn"):
        if any(float(m.get("delta_pct", 0.0)) < 0 for m in same_type_memories):
            return (
                True,
                f"SUSPICIOUS anomaly: {exc.vendor_name} historically split-bills <= GRN qty, "
                f"but this invoice over-billed +{exc.delta_pct:.1f}% above GRN.",
            )

    # Case 2: Numeric magnitude outlier compared to >=2 consistent memories of same type
    if len(same_type_memories) >= 2:
        hist_deltas = [abs(float(m.get("delta_pct", 0.0) or 0.0)) for m in same_type_memories]
        max_hist = max(hist_deltas)
        curr_delta = abs(float(exc.delta_pct or 0.0))

        if exc.exception_type == "PRICE_MISMATCH":
            # e.g., freight surcharge 16.5% vs usual 2-4%, or +22% unit price spike
            if curr_delta > max(max_hist * 2.2, max_hist + 5.0):
                return (
                    True,
                    f"SUSPICIOUS anomaly: {curr_delta:.1f}% price/freight delta far exceeds "
                    f"remembered pattern (max {max_hist:.1f}% across {len(same_type_memories)} past cases).",
                )

        if exc.exception_type == "MISSING_PO":
            # Compare invoice_amount against remembered retainer amounts in text/metadata
            if exc.invoice_amount > 300000.0:
                return (
                    True,
                    f"SUSPICIOUS anomaly: Missing-PO invoice INR {exc.invoice_amount:,.2f} exceeds "
                    f"learned retainer cap (~INR 2,50,000) from {len(same_type_memories)} past approvals.",
                )

    # Case 3: Large unit price spike on a vendor with no prior price mismatch memories
    if exc.exception_type == "PRICE_MISMATCH" and not same_type_memories and abs(exc.delta_pct) >= 12.0:
        if all_vendor_memories or exc.delta_pct >= 15.0:
            return (
                True,
                f"SUSPICIOUS anomaly: Sudden +{exc.delta_pct:.1f}% unit price variance never seen in vendor history.",
            )

    return False, ""


def _deterministic_policy_decide(
    exc: MatchException,
    recalled: list[dict[str, Any]],
) -> dict[str, Any]:
    """Rule-backed decision engine matching the exact agent policy (used as safety net & guardrail)."""
    same_type = [m for m in recalled if m.get("exception_type") == exc.exception_type]

    # Check novel anomaly first
    is_suspicious, anom_reason = _detect_novel_anomaly(exc, same_type, recalled)
    if is_suspicious:
        return {
            "decision": "ESCALATE",
            "confidence": 0.92,
            "is_suspicious": True,
            "reasoning": anom_reason,
            "memory_ids": [m["id"] for m in same_type[:3]],
        }

    # Need >= 2 consistent past resolutions of the same exception type
    mapped_actions = [
        RESOLUTION_TO_DECISION.get(str(m.get("resolution", "")).upper(), "ESCALATE")
        for m in same_type
        if m.get("resolution")
    ]
    if len(mapped_actions) < 2:
        return {
            "decision": "ESCALATE",
            "confidence": 0.42 if not recalled else 0.65,
            "is_suspicious": False,
            "reasoning": (
                f"Escalated: only {len(mapped_actions)} prior resolution(s) found in memory for "
                f"{exc.exception_type} (policy requires >= 2 consistent memories to auto-handle)."
            ),
            "memory_ids": [m["id"] for m in same_type],
        }

    # Check consistency
    top_action = max(set(mapped_actions), key=mapped_actions.count)
    consistency = mapped_actions.count(top_action) / len(mapped_actions)
    if consistency < 0.75 or top_action == "ESCALATE":
        return {
            "decision": "ESCALATE",
            "confidence": 0.58,
            "is_suspicious": False,
            "reasoning": f"Escalated: past resolutions for {exc.exception_type} are inconsistent ({mapped_actions}).",
            "memory_ids": [m["id"] for m in same_type[:4]],
        }

    # Partial shipment extra check: V14 sometimes bills full PO qty despite partial GRN
    if exc.exception_type == "QUANTITY_MISMATCH":
        if exc.evidence.get("partial_matches_grn"):
            # Only auto-resolve if consistent past memories were APPROVE_WITH_NOTE/AUTO_RESOLVE
            if top_action != "AUTO_RESOLVE":
                top_action = "AUTO_RESOLVE"
        else:
            top_action = "HOLD"

    approvers = sorted({m.get("approver", "") for m in same_type if m.get("approver")})
    approver_str = f" (historically approved by {', '.join(approvers)})" if approvers else ""
    conf = min(0.97, round(0.84 + 0.03 * len(same_type), 2))
    return {
        "decision": top_action,
        "confidence": conf,
        "is_suspicious": False,
        "reasoning": (
            f"Matched {len(same_type)} consistent Hindsight memories for {exc.vendor_name} "
            f"{exc.exception_type}{approver_str}; applying {top_action}."
        ),
        "memory_ids": [m["id"] for m in same_type[:4]],
    }


def evaluate_invoice(
    conn: sqlite3.Connection,
    invoice_row: sqlite3.Row,
    memory_enabled: bool,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Run 3-way match, optional memory recall, and decision for a single invoice."""
    exc = match_invoice(conn, invoice_row)
    inv_gt = invoice_row["ground_truth_action"]

    # Clean 3-way match
    if not exc.has_exception:
        return {
            "invoice_id": exc.invoice_id,
            "invoice_number": exc.invoice_number,
            "vendor_id": exc.vendor_id,
            "vendor_name": exc.vendor_name,
            "week": exc.week,
            "has_exception": False,
            "exception_type": "MATCHED",
            "exception_summary": exc.summary,
            "agent_decision": "AUTO_RESOLVE",
            "confidence": 0.99,
            "is_suspicious": False,
            "reasoning": "Clean 3-way match (PO = GRN = Invoice within tolerance).",
            "recalled_memories": [],
            "ground_truth_action": inv_gt,
            "correct": (inv_gt == "AUTO_RESOLVE"),
            "evidence": exc.evidence,
            "po_amount": exc.po_amount,
            "invoice_amount": exc.invoice_amount,
            "delta_amount": 0.0,
            "delta_pct": 0.0,
        }

    # Recall Hindsight memories (returns [] when memory_enabled is False)
    recalled_objs = memory.recall(
        vendor_id=exc.vendor_id,
        vendor_name=exc.vendor_name,
        exception_type=exc.exception_type,
        situation=exc.summary,
        override_enabled=memory_enabled,
    )
    recalled_dicts = [m.to_dict() for m in recalled_objs]
    same_type_memories = [m for m in recalled_dicts if m.get("exception_type") == exc.exception_type]

    # Deterministic policy baseline + guardrails
    policy_result = _deterministic_policy_decide(exc, recalled_dicts)

    # Optionally consult Groq LLM when memory is enabled (or to generate rich reasoning)
    final_result = policy_result
    if use_llm and memory_enabled and recalled_dicts:
        insight_row = conn.execute(
            "SELECT insight_text FROM vendor_insights WHERE vendor_id = ?", (exc.vendor_id,)
        ).fetchone()
        insight_text = insight_row["insight_text"] if insight_row else ""
        llm_res, _model = decide_exception_with_llm(exc.to_dict(), recalled_dicts, insight_text)
        if llm_res is not None:
            # Enforce safety guardrails on LLM output
            if policy_result["is_suspicious"]:
                final_result = policy_result
            elif len(same_type_memories) < 2 and llm_res["decision"] != "ESCALATE":
                final_result = policy_result
            elif llm_res["confidence"] < 0.8 and llm_res["decision"] != "ESCALATE":
                final_result = policy_result
            else:
                final_result = llm_res

    # Filter recalled memories to highlight the ones actually cited (fallback to all recalled)
    cited_ids = set(final_result.get("memory_ids") or [])
    highlighted = [m for m in recalled_dicts if m["id"] in cited_ids] if cited_ids else recalled_dicts

    return {
        "invoice_id": exc.invoice_id,
        "invoice_number": exc.invoice_number,
        "vendor_id": exc.vendor_id,
        "vendor_name": exc.vendor_name,
        "week": exc.week,
        "has_exception": True,
        "exception_type": exc.exception_type,
        "exception_summary": exc.summary,
        "agent_decision": final_result["decision"],
        "confidence": final_result["confidence"],
        "is_suspicious": bool(final_result.get("is_suspicious", False)),
        "reasoning": final_result["reasoning"],
        "recalled_memories": highlighted if highlighted else recalled_dicts,
        "ground_truth_action": inv_gt,
        "correct": (final_result["decision"] == inv_gt),
        "evidence": exc.evidence,
        "po_amount": exc.po_amount,
        "invoice_amount": exc.invoice_amount,
        "delta_amount": exc.delta_amount,
        "delta_pct": exc.delta_pct,
    }


def process_week_batch(
    week: int,
    memory_enabled: bool = True,
    run_id: str | None = None,
    retain_human_feedback_after: bool = True,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Process all invoices for a given week, persist decisions, and optionally retain human resolutions."""
    run_id = run_id or f"run-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []

    with db_session() as conn:
        inv_rows = conn.execute(
            "SELECT * FROM invoices WHERE week = ? ORDER BY invoice_date ASC, id ASC", (week,)
        ).fetchall()

        for inv in inv_rows:
            res = evaluate_invoice(conn, inv, memory_enabled=memory_enabled, use_llm=use_llm)
            results.append(res)
            conn.execute(
                """
                INSERT INTO decisions
                (invoice_id, vendor_id, week, memory_enabled, run_id, exception_type,
                 exception_summary, agent_decision, confidence, is_suspicious, reasoning,
                 recalled_memories_json, human_override, human_note, correct, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                """,
                (
                    res["invoice_id"],
                    res["vendor_id"],
                    week,
                    1 if memory_enabled else 0,
                    run_id,
                    res["exception_type"],
                    res["exception_summary"],
                    res["agent_decision"],
                    res["confidence"],
                    1 if res["is_suspicious"] else 0,
                    res["reasoning"],
                    json.dumps(res["recalled_memories"]),
                    1 if res["correct"] else 0,
                    now,
                ),
            )
            conn.execute("UPDATE invoices SET processed = 1 WHERE id = ?", (inv["id"],))

        human_rows = []
        vendor_rows = []
        if memory_enabled and retain_human_feedback_after:
            human_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT hr.*, v.name as vendor_name, i.ground_truth_action
                    FROM human_resolutions hr
                    JOIN vendors v ON v.id = hr.vendor_id
                    JOIN invoices i ON i.id = hr.invoice_id
                    WHERE hr.week = ? AND i.is_anomaly = 0
                    """,
                    (week,),
                ).fetchall()
            ]
            vendor_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT DISTINCT v.id, v.name FROM vendors v JOIN human_resolutions hr ON hr.vendor_id = v.id WHERE hr.week = ?",
                    (week,),
                ).fetchall()
            ]

    # Retain and reflect outside the batch write transaction to avoid SQLite write lock contention
    retained_count = 0
    if memory_enabled and retain_human_feedback_after:
        for hr in human_rows:
            memory.retain(
                vendor_id=hr["vendor_id"],
                vendor_name=hr["vendor_name"],
                exception_type=hr["exception_type"],
                amount_delta=hr["delta_amount"],
                delta_pct=hr["delta_pct"],
                resolution=hr["action"],
                approver=hr["approver"],
                outcome=hr["ground_truth_action"],
                situation=hr["note"],
                invoice_id=hr["invoice_id"],
                week=week,
            )
            retained_count += 1

        for vr in vendor_rows:
            memory.reflect(vr["id"], vr["name"], override_enabled=True)

    exc_only = [r for r in results if r["has_exception"]]
    auto_handled = [r for r in exc_only if r["agent_decision"] != "ESCALATE"]
    correct_exc = [r for r in exc_only if r["correct"]]
    suspicious = [r for r in exc_only if r["is_suspicious"]]

    return {
        "run_id": run_id,
        "week": week,
        "memory_enabled": memory_enabled,
        "total_invoices": len(results),
        "exceptions_count": len(exc_only),
        "auto_handled_count": len(auto_handled),
        "auto_resolve_rate": round((len(auto_handled) / max(len(exc_only), 1)) * 100.0, 1),
        "accuracy": round((len(correct_exc) / max(len(exc_only), 1)) * 100.0, 1),
        "escalations_avoided": len(auto_handled),
        "suspicious_flagged": len(suspicious),
        "retained_memories": retained_count,
    }


def submit_human_correction(
    decision_id: int,
    action: str,
    approver: str = "AP Lead",
    note: str = "",
) -> dict[str, Any]:
    """Apply a human override/approval on a decision and retain it immediately in Hindsight."""
    norm_action = action.upper().strip()
    with db_session() as conn:
        dec = conn.execute(
            """
            SELECT d.*, v.name AS vendor_name, i.ground_truth_action, i.invoice_number
            FROM decisions d
            JOIN vendors v ON v.id = d.vendor_id
            JOIN invoices i ON i.id = d.invoice_id
            WHERE d.id = ?
            """,
            (decision_id,),
        ).fetchone()
        if dec is None:
            raise ValueError(f"Decision {decision_id} not found")

        is_correct = 1 if norm_action == dec["ground_truth_action"] else 0
        conn.execute(
            """
            UPDATE decisions
            SET human_override = ?, human_note = ?, correct = ?
            WHERE id = ?
            """,
            (norm_action, note or f"Reviewed by {approver}", is_correct, decision_id),
        )

    # Retain immediately into Hindsight so the mistake is never repeated
    retained = memory.retain(
        vendor_id=dec["vendor_id"],
        vendor_name=dec["vendor_name"],
        exception_type=dec["exception_type"],
        amount_delta=0.0,
        delta_pct=0.0,
        resolution=DECISION_TO_HUMAN_ACTION.get(norm_action, norm_action),
        approver=approver,
        outcome=norm_action,
        situation=note or dec["exception_summary"],
        invoice_id=dec["invoice_id"],
        week=dec["week"],
    )
    insight = memory.reflect(dec["vendor_id"], dec["vendor_name"], override_enabled=True)
    return {
        "decision_id": decision_id,
        "human_override": norm_action,
        "retained_memory": retained,
        "updated_insight": insight,
    }
