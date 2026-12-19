"""Hindsight memory wrapper for LedgerMind.

All interactions with Hindsight Cloud (vectorize-io/hindsight) are isolated
inside this module: retain(), recall(), reflect(), and MEMORY_ENABLED toggle.
Falls back gracefully to a local SQLite mirror if Hindsight Cloud is
unconfigured or unreachable, surfacing a warning status for the UI.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv

from app.db import db_session

load_dotenv()

MEMORY_ENABLED: bool = os.getenv("MEMORY_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
BASE_BANK_ID: str = os.getenv("HINDSIGHT_BANK_ID", "ledgermind-ap-prod").strip() or "ledgermind-ap-prod"
_BANK_GENERATION: int = 1
_LAST_WARNING: str | None = None
_LAST_MODE: str = "uninitialized"


@dataclass
class RecalledMemory:
    """Normalized memory snippet returned to the agent and UI 'Why?' drawer."""

    id: str
    text: str
    memory_type: str
    vendor_id: str
    exception_type: str
    resolution: str
    approver: str
    outcome: str
    delta_pct: float = 0.0
    score: float = 1.0
    source: str = "hindsight_cloud"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_memory_enabled() -> bool:
    return MEMORY_ENABLED


def set_memory_enabled(enabled: bool) -> bool:
    global MEMORY_ENABLED
    MEMORY_ENABLED = bool(enabled)
    return MEMORY_ENABLED


def get_bank_id() -> str:
    """Return active Hindsight bank_id (increments on demo reset for clean isolation)."""
    return BASE_BANK_ID if _BANK_GENERATION == 1 else f"{BASE_BANK_ID}-r{_BANK_GENERATION}"


def get_memory_status() -> dict[str, Any]:
    """Return current Hindsight connection mode, warning banner text, and bank info."""
    api_key = os.getenv("HINDSIGHT_API_KEY", "").strip()
    api_url = os.getenv("HINDSIGHT_API_URL", "https://api.hindsight.vectorize.io").strip()
    configured = bool(api_key and not api_key.startswith("your_"))
    return {
        "memory_enabled": MEMORY_ENABLED,
        "bank_id": get_bank_id(),
        "hindsight_configured": configured,
        "hindsight_url": api_url,
        "mode": _LAST_MODE if _LAST_MODE != "uninitialized" else ("hindsight_cloud" if configured else "local_fallback"),
        "warning": _LAST_WARNING or (
            None if configured else "HINDSIGHT_API_KEY not configured; running with local SQLite memory mirror."
        ),
    }


def _get_hindsight_client() -> Any | None:
    """Instantiate Hindsight SDK client if configured and installed."""
    global _LAST_WARNING, _LAST_MODE
    api_key = os.getenv("HINDSIGHT_API_KEY", "").strip()
    api_url = os.getenv("HINDSIGHT_API_URL", "https://api.hindsight.vectorize.io").strip()
    if not api_key or api_key.startswith("your_"):
        _LAST_MODE = "local_fallback"
        _LAST_WARNING = "HINDSIGHT_API_KEY not configured; using local SQLite memory mirror."
        return None
    try:
        from hindsight_client import Hindsight  # type: ignore

        client = Hindsight(base_url=api_url, api_key=api_key)
        _LAST_MODE = "hindsight_cloud"
        _LAST_WARNING = None
        return client
    except Exception as exc:
        _LAST_MODE = "local_fallback"
        _LAST_WARNING = f"Hindsight client unavailable ({exc}); using local SQLite memory mirror."
        return None


def reset_memory(rotate_bank: bool = True) -> dict[str, Any]:
    """Clear local memory mirror and cached insights; optionally rotate Hindsight bank_id."""
    global _BANK_GENERATION
    if rotate_bank:
        _BANK_GENERATION += 1
    with db_session() as conn:
        conn.execute("DELETE FROM local_memory_fallback")
        conn.execute("DELETE FROM vendor_insights")
    return get_memory_status()


def retain(
    vendor_id: str,
    vendor_name: str,
    exception_type: str,
    amount_delta: float,
    delta_pct: float,
    resolution: str,
    approver: str,
    outcome: str,
    situation: str,
    invoice_id: str = "",
    week: int = 1,
) -> dict[str, Any]:
    """Store a processed exception and its human-confirmed resolution in Hindsight memory."""
    global _LAST_WARNING, _LAST_MODE
    now = datetime.now(timezone.utc).isoformat()
    mem_id = f"mem-{uuid.uuid4().hex[:10]}"
    bank_id = get_bank_id()

    content = (
        f"Vendor {vendor_name} ({vendor_id}) had a {exception_type} exception on invoice {invoice_id or 'N/A'} "
        f"(Week {week}). Situation: {situation}. Delta: INR {amount_delta:,.2f} ({delta_pct:.2f}%). "
        f"Human resolution: {resolution} (outcome: {outcome}), approved by {approver}."
    )
    metadata = {
        "memory_id": mem_id,
        "vendor_id": vendor_id,
        "vendor_name": vendor_name,
        "exception_type": exception_type,
        "amount_delta": str(round(amount_delta, 2)),
        "delta_pct": str(round(delta_pct, 2)),
        "resolution": resolution,
        "approver": approver,
        "outcome": outcome,
        "invoice_id": invoice_id,
        "week": str(week),
    }
    tags = [f"vendor:{vendor_id}", f"exc:{exception_type}", f"res:{resolution}"]

    # Always mirror locally for fast deterministic inspection & offline resilience
    with db_session() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO local_memory_fallback
            (id, bank_id, vendor_id, exception_type, content, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (mem_id, bank_id, vendor_id, exception_type, content, json.dumps(metadata), now),
        )

    client = _get_hindsight_client()
    cloud_saved = False
    if client is not None:
        try:
            client.retain(
                bank_id=bank_id,
                content=content,
                context=f"Accounts Payable exception resolution for {vendor_name}",
                document_id=invoice_id or mem_id,
                metadata=metadata,
                tags=tags,
            )
            cloud_saved = True
            _LAST_MODE = "hindsight_cloud"
            _LAST_WARNING = None
        except Exception as exc:
            _LAST_MODE = "local_fallback"
            _LAST_WARNING = f"Hindsight retain failed ({exc}); stored in local SQLite memory mirror."

    return {"id": mem_id, "bank_id": bank_id, "cloud_saved": cloud_saved, "content": content}


def recall(
    vendor_id: str,
    vendor_name: str,
    exception_type: str,
    situation: str,
    limit: int = 8,
    override_enabled: bool | None = None,
) -> list[RecalledMemory]:
    """Query Hindsight memory by vendor + exception type + situation description."""
    global _LAST_WARNING, _LAST_MODE
    enabled = MEMORY_ENABLED if override_enabled is None else override_enabled
    if not enabled:
        return []

    bank_id = get_bank_id()
    query = (
        f"Past Accounts Payable exceptions and human resolutions for vendor {vendor_name} ({vendor_id}), "
        f"exception type {exception_type}. Current situation: {situation}"
    )

    client = _get_hindsight_client()
    results: list[RecalledMemory] = []

    if client is not None:
        try:
            resp = client.recall(
                bank_id=bank_id,
                query=query,
                max_tokens=2048,
                budget="mid",
                tags=[f"vendor:{vendor_id}"],
                tags_match="any",
            )
            raw_items = getattr(resp, "results", None) or []
            for idx, item in enumerate(raw_items[:limit]):
                meta = getattr(item, "metadata", None) or {}
                item_vid = meta.get("vendor_id", "")
                text = getattr(item, "text", str(item))
                # Ensure vendor match if metadata is missing
                if item_vid and item_vid != vendor_id:
                    continue
                if not item_vid and vendor_id not in text and vendor_name not in text:
                    continue
                results.append(
                    RecalledMemory(
                        id=str(getattr(item, "id", meta.get("memory_id", f"hs-{idx}"))),
                        text=text,
                        memory_type=str(getattr(item, "type", "experience")),
                        vendor_id=item_vid or vendor_id,
                        exception_type=str(meta.get("exception_type", exception_type)),
                        resolution=str(meta.get("resolution", "")),
                        approver=str(meta.get("approver", "")),
                        outcome=str(meta.get("outcome", "")),
                        delta_pct=float(meta.get("delta_pct", 0.0) or 0.0),
                        score=round(max(0.5, 1.0 - idx * 0.05), 2),
                        source="hindsight_cloud",
                    )
                )
            _LAST_MODE = "hindsight_cloud"
            _LAST_WARNING = None
            if results:
                return results
        except Exception as exc:
            _LAST_MODE = "local_fallback"
            _LAST_WARNING = f"Hindsight recall failed ({exc}); using local SQLite memory mirror."

    # Local fallback recall: rank matching vendor + exception_type memories
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT * FROM local_memory_fallback
            WHERE bank_id = ? AND vendor_id = ?
            ORDER BY CASE WHEN exception_type = ? THEN 0 ELSE 1 END, created_at DESC
            LIMIT ?
            """,
            (bank_id, vendor_id, exception_type, limit),
        ).fetchall()

    for idx, row in enumerate(rows):
        meta = json.loads(row["metadata_json"] or "{}")
        same_type = row["exception_type"] == exception_type
        results.append(
            RecalledMemory(
                id=row["id"],
                text=row["content"],
                memory_type="experience",
                vendor_id=row["vendor_id"],
                exception_type=row["exception_type"],
                resolution=meta.get("resolution", ""),
                approver=meta.get("approver", ""),
                outcome=meta.get("outcome", ""),
                delta_pct=float(meta.get("delta_pct", 0.0) or 0.0),
                score=round((0.95 if same_type else 0.72) - idx * 0.02, 2),
                source="local_fallback",
            )
        )
    return results


def reflect(
    vendor_id: str,
    vendor_name: str,
    override_enabled: bool | None = None,
) -> str:
    """Synthesize vendor-level AP behavior insights using Hindsight reflect()."""
    global _LAST_WARNING, _LAST_MODE
    enabled = MEMORY_ENABLED if override_enabled is None else override_enabled
    if not enabled:
        return "Memory is disabled; no vendor insights synthesized."

    bank_id = get_bank_id()
    client = _get_hindsight_client()

    if client is not None:
        try:
            resp = client.reflect(
                bank_id=bank_id,
                query=(
                    f"Summarize the recurring Accounts Payable invoice exception patterns, typical tolerances or "
                    f"percentage ranges, and standard human-approved resolutions/approvers for vendor "
                    f"{vendor_name} ({vendor_id}). Highlight any thresholds for flagging anomalies."
                ),
                budget="low",
                context="Accounts Payable Operations Policy Synthesis",
                include_facts=True,
                tags=[f"vendor:{vendor_id}"],
            )
            text = (getattr(resp, "text", None) or "").strip()
            if text:
                _LAST_MODE = "hindsight_cloud"
                _LAST_WARNING = None
                _save_vendor_insight(vendor_id, text)
                return text
        except Exception as exc:
            _LAST_MODE = "local_fallback"
            _LAST_WARNING = f"Hindsight reflect failed ({exc}); synthesized from local SQLite memory mirror."

    # Local synthesis fallback from accumulated memories
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT exception_type, metadata_json FROM local_memory_fallback
            WHERE bank_id = ? AND vendor_id = ?
            ORDER BY created_at ASC
            """,
            (bank_id, vendor_id),
        ).fetchall()

    if not rows:
        return f"No learned patterns yet for {vendor_name}."

    by_type: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        meta = json.loads(r["metadata_json"] or "{}")
        by_type.setdefault(r["exception_type"], []).append(meta)

    parts = []
    for exc_type, entries in by_type.items():
        resolutions = [e.get("resolution", "ESCALATE") for e in entries if e.get("resolution")]
        approvers = sorted({e.get("approver", "") for e in entries if e.get("approver")})
        deltas = [abs(float(e.get("delta_pct", 0.0) or 0.0)) for e in entries]
        top_res = max(set(resolutions), key=resolutions.count) if resolutions else "ESCALATE"
        if deltas and max(deltas) > 0:
            range_str = f"delta {min(deltas):.1f}%-{max(deltas):.1f}%"
        else:
            range_str = "consistent terms"
        app_str = f" by {', '.join(approvers)}" if approvers else ""
        parts.append(
            f"{len(entries)}x {exc_type} ({range_str}) -> consistently resolved as {top_res}{app_str}."
        )

    insight = f"Learned pattern for {vendor_name}: " + " ".join(parts)
    _save_vendor_insight(vendor_id, insight, memory_count=len(rows))
    return insight


def _save_vendor_insight(vendor_id: str, insight_text: str, memory_count: int | None = None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with db_session() as conn:
        if memory_count is None:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM local_memory_fallback WHERE bank_id = ? AND vendor_id = ?",
                (get_bank_id(), vendor_id),
            ).fetchone()[0]
        else:
            cnt = memory_count
        conn.execute(
            """
            INSERT OR REPLACE INTO vendor_insights (vendor_id, insight_text, memory_count, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (vendor_id, insight_text, int(cnt), now),
        )
