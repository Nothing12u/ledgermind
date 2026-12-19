"""SQLite database schema and connection helpers for LedgerMind."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "ledgermind.db"


def get_db_path() -> Path:
    """Return the configured SQLite database path."""
    raw = os.getenv("LEDGERMIND_DB_PATH", "")
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else BASE_DIR / p
    return DEFAULT_DB_PATH


def get_connection() -> sqlite3.Connection:
    """Open a SQLite connection with Row factory and foreign keys enabled."""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    """Context manager yielding a SQLite connection that commits or rolls back."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS vendors (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    gstin TEXT NOT NULL,
    category TEXT NOT NULL,
    payment_terms TEXT NOT NULL,
    city TEXT NOT NULL,
    profile_type TEXT NOT NULL,
    profile_note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL REFERENCES vendors(id),
    po_date TEXT NOT NULL,
    expected_delivery TEXT NOT NULL,
    payment_terms TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR',
    gst_rate REAL NOT NULL,
    subtotal REAL NOT NULL,
    tax_amount REAL NOT NULL,
    total_amount REAL NOT NULL,
    line_items_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN'
);

CREATE TABLE IF NOT EXISTS goods_receipts (
    grn_number TEXT PRIMARY KEY,
    po_number TEXT NOT NULL REFERENCES purchase_orders(po_number),
    vendor_id TEXT NOT NULL REFERENCES vendors(id),
    receipt_date TEXT NOT NULL,
    received_items_json TEXT NOT NULL,
    subtotal_received REAL NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS invoices (
    id TEXT PRIMARY KEY,
    invoice_number TEXT NOT NULL,
    po_number TEXT,
    vendor_id TEXT NOT NULL REFERENCES vendors(id),
    week INTEGER NOT NULL,
    invoice_date TEXT NOT NULL,
    due_date TEXT NOT NULL,
    payment_terms TEXT NOT NULL,
    gst_code TEXT NOT NULL,
    gst_rate REAL NOT NULL,
    subtotal REAL NOT NULL,
    freight_surcharge REAL NOT NULL DEFAULT 0.0,
    tax_amount REAL NOT NULL,
    total_amount REAL NOT NULL,
    line_items_json TEXT NOT NULL,
    is_duplicate INTEGER NOT NULL DEFAULT 0,
    duplicate_of TEXT,
    ground_truth_action TEXT NOT NULL,
    ground_truth_reason TEXT NOT NULL,
    ground_truth_approver TEXT NOT NULL DEFAULT '',
    is_anomaly INTEGER NOT NULL DEFAULT 0,
    processed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS human_resolutions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id TEXT NOT NULL,
    vendor_id TEXT NOT NULL REFERENCES vendors(id),
    exception_type TEXT NOT NULL,
    delta_amount REAL NOT NULL DEFAULT 0.0,
    delta_pct REAL NOT NULL DEFAULT 0.0,
    action TEXT NOT NULL,
    approver TEXT NOT NULL,
    note TEXT NOT NULL,
    resolved_at TEXT NOT NULL,
    week INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id TEXT NOT NULL REFERENCES invoices(id),
    vendor_id TEXT NOT NULL REFERENCES vendors(id),
    week INTEGER NOT NULL,
    memory_enabled INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    exception_type TEXT NOT NULL,
    exception_summary TEXT NOT NULL,
    agent_decision TEXT NOT NULL,
    confidence REAL NOT NULL,
    is_suspicious INTEGER NOT NULL DEFAULT 0,
    reasoning TEXT NOT NULL,
    recalled_memories_json TEXT NOT NULL DEFAULT '[]',
    human_override TEXT,
    human_note TEXT,
    correct INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vendor_insights (
    vendor_id TEXT PRIMARY KEY REFERENCES vendors(id),
    insight_text TEXT NOT NULL,
    memory_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS local_memory_fallback (
    id TEXT PRIMARY KEY,
    bank_id TEXT NOT NULL,
    vendor_id TEXT NOT NULL,
    exception_type TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_invoices_week ON invoices(week);
CREATE INDEX IF NOT EXISTS idx_invoices_vendor ON invoices(vendor_id);
CREATE INDEX IF NOT EXISTS idx_decisions_run ON decisions(run_id, week, memory_enabled);
CREATE INDEX IF NOT EXISTS idx_decisions_vendor ON decisions(vendor_id);
"""


def init_db(reset: bool = False) -> None:
    """Initialize SQLite schema; optionally drop existing tables for a clean reset."""
    with db_session() as conn:
        if reset:
            for tbl in (
                "local_memory_fallback",
                "vendor_insights",
                "decisions",
                "human_resolutions",
                "invoices",
                "goods_receipts",
                "purchase_orders",
                "vendors",
            ):
                conn.execute(f"DROP TABLE IF EXISTS {tbl};")
        conn.executescript(SCHEMA_SQL)
