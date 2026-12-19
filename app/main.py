"""FastAPI backend and API endpoints for LedgerMind."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import agent, memory
from app.db import BASE_DIR, db_session, init_db
from app.llm import get_llm_status

STATIC_DIR = BASE_DIR / "static"
RESULTS_PATH = BASE_DIR / "data" / "results.json"

app = FastAPI(title="LedgerMind", description="AP Exceptions Agent powered by Hindsight Memory", version="1.0.0")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class BatchRunRequest(BaseModel):
    week: int | None = None
    memory_enabled: bool | None = None
    use_llm: bool = False
    retain_after: bool = True


class HumanCorrectionRequest(BaseModel):
    action: str
    approver: str = "R. Sharma (AP Lead)"
    note: str = ""


class CompareRequest(BaseModel):
    invoice_id: str | None = None
    use_llm: bool = False


class MemoryToggleRequest(BaseModel):
    enabled: bool


@app.on_event("startup")
def _startup() -> None:
    init_db(reset=False)


@app.get("/")
def serve_index() -> FileResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="static/index.html not found")
    return FileResponse(str(index_file))


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    with db_session() as conn:
        inv_total = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        dec_total = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
        mem_on_weeks = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT week FROM decisions WHERE memory_enabled = 1 ORDER BY week"
            ).fetchall()
        ]
        mem_off_weeks = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT week FROM decisions WHERE memory_enabled = 0 ORDER BY week"
            ).fetchall()
        ]
    return {
        "memory": memory.get_memory_status(),
        "llm": get_llm_status(),
        "invoices_total": inv_total,
        "decisions_total": dec_total,
        "weeks_processed_memory_on": mem_on_weeks,
        "weeks_processed_memory_off": mem_off_weeks,
    }


@app.post("/api/memory/toggle")
def toggle_memory(req: MemoryToggleRequest) -> dict[str, Any]:
    enabled = memory.set_memory_enabled(req.enabled)
    return {"memory_enabled": enabled, "status": memory.get_memory_status()}


@app.post("/api/batch/next")
def process_next_batch(req: BatchRunRequest | None = None) -> dict[str, Any]:
    req = req or BatchRunRequest()
    mem_on = memory.is_memory_enabled() if req.memory_enabled is None else req.memory_enabled
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT MIN(week) AS next_week FROM (
                SELECT DISTINCT week FROM invoices
                WHERE week NOT IN (SELECT DISTINCT week FROM decisions WHERE memory_enabled = ?)
            )
            """,
            (1 if mem_on else 0,),
        ).fetchone()
        next_week = row["next_week"] if row and row["next_week"] is not None else None
    if next_week is None:
        return {"done": True, "message": "All 3 weeks already processed for this memory mode."}
    summary = agent.process_week_batch(
        week=int(next_week),
        memory_enabled=mem_on,
        retain_human_feedback_after=req.retain_after,
        use_llm=req.use_llm,
    )
    return {"done": False, "batch": summary}


@app.post("/api/batch/run")
def run_batch(req: BatchRunRequest) -> dict[str, Any]:
    week = req.week or 1
    if week not in (1, 2, 3):
        raise HTTPException(status_code=400, detail="week must be 1, 2, or 3")
    mem_on = memory.is_memory_enabled() if req.memory_enabled is None else req.memory_enabled
    summary = agent.process_week_batch(
        week=week,
        memory_enabled=mem_on,
        retain_human_feedback_after=req.retain_after,
        use_llm=req.use_llm,
    )
    return {"batch": summary}


def _reset_state() -> None:
    with db_session() as conn:
        conn.execute("DELETE FROM decisions")
        conn.execute("UPDATE invoices SET processed = 0")
    memory.reset_memory(rotate_bank=True)


@app.post("/api/reset")
def reset_demo() -> dict[str, Any]:
    _reset_state()
    return {"reset": True, "status": get_status()}


def _compute_metrics_from_db() -> dict[str, Any]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT d.week, d.memory_enabled, d.agent_decision, d.is_suspicious, d.correct,
                   d.exception_type, d.human_override
            FROM decisions d
            WHERE d.exception_type != 'MATCHED'
            """
        ).fetchall()

    series: dict[str, dict[int, dict[str, Any]]] = {"memory_off": {}, "memory_on": {}}
    for mode_key, flag in (("memory_off", 0), ("memory_on", 1)):
        for wk in (1, 2, 3):
            wk_rows = [r for r in rows if r["week"] == wk and r["memory_enabled"] == flag]
            total_exc = len(wk_rows)
            auto_handled = sum(1 for r in wk_rows if r["agent_decision"] != "ESCALATE")
            correct_cnt = sum(1 for r in wk_rows if r["correct"] == 1)
            susp_cnt = sum(1 for r in wk_rows if r["is_suspicious"] == 1)
            series[mode_key][wk] = {
                "week": wk,
                "exceptions": total_exc,
                "auto_handled": auto_handled,
                "escalated": total_exc - auto_handled,
                "auto_resolve_rate": round((auto_handled / max(total_exc, 1)) * 100.0, 1) if total_exc else 0.0,
                "accuracy": round((correct_cnt / max(total_exc, 1)) * 100.0, 1) if total_exc else 0.0,
                "suspicious_caught": susp_cnt,
            }

    on_rows = [r for r in rows if r["memory_enabled"] == 1]
    off_rows = [r for r in rows if r["memory_enabled"] == 0]
    on_auto = sum(1 for r in on_rows if r["agent_decision"] != "ESCALATE")
    on_correct = sum(1 for r in on_rows if r["correct"] == 1)
    on_susp = sum(1 for r in on_rows if r["is_suspicious"] == 1)
    off_auto = sum(1 for r in off_rows if r["agent_decision"] != "ESCALATE")

    return {
        "weeks": [1, 2, 3],
        "memory_off": [series["memory_off"][w] for w in (1, 2, 3)],
        "memory_on": [series["memory_on"][w] for w in (1, 2, 3)],
        "totals": {
            "memory_on_exceptions": len(on_rows),
            "memory_on_auto_resolve_rate": round((on_auto / max(len(on_rows), 1)) * 100.0, 1) if on_rows else 0.0,
            "memory_on_accuracy": round((on_correct / max(len(on_rows), 1)) * 100.0, 1) if on_rows else 0.0,
            "memory_off_auto_resolve_rate": round((off_auto / max(len(off_rows), 1)) * 100.0, 1) if off_rows else 0.0,
            "escalations_avoided": on_auto,
            "suspicious_caught": on_susp,
        },
    }


@app.post("/api/demo/run")
def run_full_demo(use_llm: bool = False) -> dict[str, Any]:
    """Run the scripted 60-second story: Memory OFF baseline vs Week 1 -> Week 2 -> Week 3 with Hindsight."""
    _reset_state()
    off_run_id = f"demo-off-{uuid.uuid4().hex[:6]}"
    on_run_id = f"demo-on-{uuid.uuid4().hex[:6]}"

    off_batches = []
    for wk in (1, 2, 3):
        off_batches.append(
            agent.process_week_batch(
                week=wk,
                memory_enabled=False,
                run_id=off_run_id,
                retain_human_feedback_after=False,
                use_llm=False,
            )
        )

    memory.reset_memory(rotate_bank=True)
    memory.set_memory_enabled(True)
    on_batches = []
    for wk in (1, 2, 3):
        on_batches.append(
            agent.process_week_batch(
                week=wk,
                memory_enabled=True,
                run_id=on_run_id,
                retain_human_feedback_after=True,
                use_llm=use_llm,
            )
        )

    metrics = _compute_metrics_from_db()
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    # Fetch a featured Week 3 anomaly + a Week 3 auto-resolved invoice for immediate storytelling
    with db_session() as conn:
        anomalies = [
            dict(r)
            for r in conn.execute(
                """
                SELECT d.id, d.invoice_id, i.invoice_number, v.name AS vendor_name,
                       d.exception_type, d.agent_decision, d.confidence, d.reasoning
                FROM decisions d
                JOIN invoices i ON i.id = d.invoice_id
                JOIN vendors v ON v.id = d.vendor_id
                WHERE d.memory_enabled = 1 AND d.week = 3 AND d.is_suspicious = 1
                LIMIT 5
                """
            ).fetchall()
        ]

    return {
        "story": [
            {"week": 1, "title": "Week 1: Cold Start", "detail": "Hindsight bank empty -> agent escalates exceptions safely.", "summary": on_batches[0]},
            {"week": 2, "title": "Week 2: Pattern Learning", "detail": "Hindsight recalls Week 1 AP clerk resolutions -> auto-resolving begins.", "summary": on_batches[1]},
            {"week": 3, "title": "Week 3: Autonomous + Anomaly Guard", "detail": "Auto-resolves recurring patterns & flags suspicious Week 3 outliers.", "summary": on_batches[2]},
        ],
        "memory_off_batches": off_batches,
        "memory_on_batches": on_batches,
        "metrics": metrics,
        "anomalies": anomalies,
    }


@app.get("/api/decisions")
def list_decisions(
    week: int | None = Query(default=None),
    memory_enabled: int | None = Query(default=1),
    only_exceptions: bool = Query(default=True),
    suspicious_only: bool = Query(default=False),
    exception_type: str | None = Query(default=None),
    limit: int = Query(default=150, le=500),
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []
    if week is not None:
        clauses.append("d.week = ?")
        params.append(week)
    if memory_enabled is not None:
        clauses.append("d.memory_enabled = ?")
        params.append(memory_enabled)
    if only_exceptions:
        clauses.append("d.exception_type != 'MATCHED'")
    if suspicious_only:
        clauses.append("d.is_suspicious = 1")
    if exception_type:
        clauses.append("d.exception_type = ?")
        params.append(exception_type)

    sql = f"""
        SELECT d.*, i.invoice_number, i.total_amount, i.po_number, i.ground_truth_action,
               i.is_anomaly, v.name AS vendor_name, v.city AS vendor_city
        FROM decisions d
        JOIN invoices i ON i.id = d.invoice_id
        JOIN vendors v ON v.id = d.vendor_id
        WHERE {' AND '.join(clauses)}
        ORDER BY d.week DESC, d.is_suspicious DESC, d.id DESC
        LIMIT ?
    """
    params.append(limit)
    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()

    items = []
    for r in rows:
        item = dict(r)
        item["recalled_memories"] = json.loads(item.pop("recalled_memories_json", "[]") or "[]")
        items.append(item)
    return {"count": len(items), "decisions": items}


@app.post("/api/decisions/{decision_id}/correct")
def correct_decision(decision_id: int, req: HumanCorrectionRequest) -> dict[str, Any]:
    try:
        res = agent.submit_human_correction(
            decision_id=decision_id,
            action=req.action,
            approver=req.approver,
            note=req.note,
        )
        return res
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/vendors/insights")
def list_vendor_insights() -> dict[str, Any]:
    bank_id = memory.get_bank_id()
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT v.id, v.name, v.category, v.city, v.payment_terms,
                   vi.insight_text, vi.memory_count, vi.updated_at,
                   (SELECT COUNT(*) FROM local_memory_fallback lm
                    WHERE lm.bank_id = ? AND lm.vendor_id = v.id) AS live_memories
            FROM vendors v
            LEFT JOIN vendor_insights vi ON vi.vendor_id = v.id
            ORDER BY live_memories DESC, v.id ASC
            """,
            (bank_id,),
        ).fetchall()
    return {"vendors": [dict(r) for r in rows]}


@app.post("/api/vendors/{vendor_id}/reflect")
def trigger_vendor_reflect(vendor_id: str) -> dict[str, Any]:
    with db_session() as conn:
        v = conn.execute("SELECT id, name FROM vendors WHERE id = ?", (vendor_id,)).fetchone()
        if not v:
            raise HTTPException(status_code=404, detail="Vendor not found")
    insight = memory.reflect(v["id"], v["name"], override_enabled=True)
    return {"vendor_id": v["id"], "vendor_name": v["name"], "insight": insight}


@app.get("/api/metrics")
def get_metrics() -> dict[str, Any]:
    metrics = _compute_metrics_from_db()
    if metrics["totals"]["memory_on_exceptions"] == 0 and RESULTS_PATH.exists():
        try:
            saved = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
            return {"source": "results.json", "metrics": saved}
        except Exception:
            pass
    return {"source": "live_db", "metrics": metrics}


@app.get("/api/invoices/sample")
def get_sample_invoices() -> dict[str, Any]:
    """Return interesting Week 2/3 exception invoices for the Side-by-Side comparison picker."""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT i.id, i.invoice_number, i.week, i.total_amount, i.is_anomaly,
                   i.ground_truth_action, i.ground_truth_reason, v.id AS vendor_id, v.name AS vendor_name
            FROM invoices i
            JOIN vendors v ON v.id = i.vendor_id
            WHERE i.week IN (2, 3) AND i.ground_truth_reason != 'Exact 3-way match within tolerance.'
            ORDER BY i.is_anomaly DESC, i.week DESC, i.id ASC
            LIMIT 30
            """
        ).fetchall()
    return {"invoices": [dict(r) for r in rows]}


@app.post("/api/compare")
def compare_side_by_side(req: CompareRequest) -> dict[str, Any]:
    """Run the exact same invoice through No Memory vs With Hindsight Memory side by side."""
    with db_session() as conn:
        if req.invoice_id:
            inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (req.invoice_id,)).fetchone()
        else:
            # Default to a recurring Week 3 freight surcharge invoice from V01
            inv = conn.execute(
                """
                SELECT * FROM invoices
                WHERE vendor_id = 'V01' AND week = 3 AND is_anomaly = 0 AND freight_surcharge > 0
                LIMIT 1
                """
            ).fetchone()
        if inv is None:
            raise HTTPException(status_code=404, detail="Invoice not found")

        without_mem = agent.evaluate_invoice(conn, inv, memory_enabled=False, use_llm=False)
        with_mem = agent.evaluate_invoice(conn, inv, memory_enabled=True, use_llm=req.use_llm)

    return {
        "invoice_id": inv["id"],
        "invoice_number": inv["invoice_number"],
        "week": inv["week"],
        "without_memory": without_mem,
        "with_memory": with_mem,
    }
