"""Deterministic 3-way matcher (PO vs Goods Receipt vs Invoice) with tolerance rules.

Produces structured MatchException objects without any LLM calls.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any


PRICE_TOLERANCE_PCT = 0.5
PRICE_TOLERANCE_INR = 50.0


@dataclass
class MatchException:
    """Structured outcome of deterministic 3-way invoice matching."""

    invoice_id: str
    invoice_number: str
    vendor_id: str
    vendor_name: str
    week: int
    has_exception: bool
    exception_type: str  # MATCHED, PRICE_MISMATCH, QUANTITY_MISMATCH, DUPLICATE_INVOICE, WRONG_TAX_CODE, MISSING_PO, PAYMENT_TERMS_MISMATCH
    secondary_exceptions: list[str] = field(default_factory=list)
    po_amount: float = 0.0
    grn_amount: float = 0.0
    invoice_amount: float = 0.0
    delta_amount: float = 0.0
    delta_pct: float = 0.0
    summary: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _total_qty(items_json: str, qty_key: str = "qty") -> float:
    items = json.loads(items_json or "[]")
    return sum(float(item.get(qty_key, 0)) for item in items)


def match_invoice(conn: sqlite3.Connection, invoice_row: sqlite3.Row) -> MatchException:
    """Run deterministic 3-way match on a single invoice row."""
    inv = dict(invoice_row)
    vendor = dict(
        conn.execute("SELECT * FROM vendors WHERE id = ?", (inv["vendor_id"],)).fetchone()
    )
    inv_items = json.loads(inv["line_items_json"] or "[]")
    inv_qty = sum(float(i.get("qty", 0)) for i in inv_items)
    inv_unit_price = float(inv_items[0].get("unit_price", 0.0)) if inv_items else 0.0

    # 1. Duplicate invoice check
    normalized_num = inv["invoice_number"].removesuffix("-DUP")
    dup_row = conn.execute(
        """
        SELECT id, invoice_number, total_amount FROM invoices
        WHERE vendor_id = ? AND id != ?
          AND (invoice_number = ? OR invoice_number = ?)
          AND week <= ?
        ORDER BY week ASC, id ASC LIMIT 1
        """,
        (inv["vendor_id"], inv["id"], normalized_num, inv["invoice_number"], inv["week"]),
    ).fetchone()

    if inv["is_duplicate"] == 1 or (dup_row and inv["id"] > dup_row["id"]):
        ref_num = inv["duplicate_of"] or (dup_row["invoice_number"] if dup_row else normalized_num)
        return MatchException(
            invoice_id=inv["id"],
            invoice_number=inv["invoice_number"],
            vendor_id=inv["vendor_id"],
            vendor_name=vendor["name"],
            week=inv["week"],
            has_exception=True,
            exception_type="DUPLICATE_INVOICE",
            po_amount=inv["total_amount"],
            grn_amount=inv["total_amount"],
            invoice_amount=inv["total_amount"],
            delta_amount=inv["total_amount"],
            delta_pct=100.0,
            summary=f"Duplicate invoice {inv['invoice_number']} matches prior invoice {ref_num} for INR {inv['total_amount']:,.2f}.",
            evidence={
                "duplicate_of": ref_num,
                "invoice_total": inv["total_amount"],
                "po_number": inv["po_number"],
            },
        )

    # 2. Missing PO check
    po_row = None
    if inv["po_number"]:
        po_row = conn.execute(
            "SELECT * FROM purchase_orders WHERE po_number = ?", (inv["po_number"],)
        ).fetchone()

    if po_row is None:
        return MatchException(
            invoice_id=inv["id"],
            invoice_number=inv["invoice_number"],
            vendor_id=inv["vendor_id"],
            vendor_name=vendor["name"],
            week=inv["week"],
            has_exception=True,
            exception_type="MISSING_PO",
            po_amount=0.0,
            grn_amount=0.0,
            invoice_amount=inv["total_amount"],
            delta_amount=inv["total_amount"],
            delta_pct=100.0,
            summary=f"No Purchase Order linked to invoice {inv['invoice_number']} for INR {inv['total_amount']:,.2f}.",
            evidence={
                "invoice_total": inv["total_amount"],
                "subtotal": inv["subtotal"],
                "gst_rate": inv["gst_rate"],
                "payment_terms": inv["payment_terms"],
            },
        )

    po = dict(po_row)
    grn_row = conn.execute(
        "SELECT * FROM goods_receipts WHERE po_number = ? ORDER BY receipt_date DESC LIMIT 1",
        (po["po_number"],),
    ).fetchone()
    grn = dict(grn_row) if grn_row else None

    po_items = json.loads(po["line_items_json"] or "[]")
    po_qty = sum(float(i.get("qty", 0)) for i in po_items)
    po_unit_price = float(po_items[0].get("unit_price", 0.0)) if po_items else 0.0
    grn_qty = _total_qty(grn["received_items_json"], "qty_received") if grn else 0.0
    grn_amt = grn["subtotal_received"] if grn else 0.0

    findings: list[tuple[str, float, float, str]] = []

    # 3. Quantity mismatch (Invoice vs GRN vs PO)
    if abs(inv_qty - po_qty) > 1e-6 or abs(inv_qty - grn_qty) > 1e-6:
        if inv_qty > grn_qty:
            diff_amt = round((inv_qty - grn_qty) * po_unit_price, 2)
            diff_pct = round(((inv_qty - grn_qty) / max(po_qty, 1.0)) * 100.0, 2)
            msg = f"Over-billed quantity: invoiced {int(inv_qty)} units vs GRN {int(grn_qty)} units (PO {int(po_qty)})."
        else:
            diff_amt = round((inv_qty - po_qty) * po_unit_price, 2)
            diff_pct = round(((inv_qty - po_qty) / max(po_qty, 1.0)) * 100.0, 2)
            msg = f"Partial delivery billed: invoiced {int(inv_qty)} units matching GRN {int(grn_qty)} against PO {int(po_qty)}."
        findings.append(("QUANTITY_MISMATCH", diff_amt, diff_pct, msg))

    # 4. Price mismatch (unit price delta OR freight surcharge beyond tolerance)
    expected_subtotal_for_qty = round(inv_qty * po_unit_price, 2)
    actual_pretax = round(inv["subtotal"] + inv["freight_surcharge"], 2)
    price_delta = round(actual_pretax - expected_subtotal_for_qty, 2)
    price_delta_pct = round((price_delta / max(expected_subtotal_for_qty, 1.0)) * 100.0, 2)

    if abs(price_delta) > PRICE_TOLERANCE_INR and abs(price_delta_pct) > PRICE_TOLERANCE_PCT:
        if inv["freight_surcharge"] > 0 and abs(inv_unit_price - po_unit_price) <= 1e-2:
            freight_pct = round((inv["freight_surcharge"] / max(inv["subtotal"], 1.0)) * 100.0, 2)
            msg = (
                f"Freight surcharge of INR {inv['freight_surcharge']:,.2f} ({freight_pct}%) added "
                f"above PO subtotal INR {po['subtotal']:,.2f}."
            )
            price_delta_pct = freight_pct
        else:
            msg = (
                f"Unit price mismatch: billed INR {inv_unit_price:,.2f}/unit vs PO INR {po_unit_price:,.2f}/unit "
                f"(+{price_delta_pct:+.2f}%, delta INR {price_delta:,.2f})."
            )
        findings.append(("PRICE_MISMATCH", price_delta, price_delta_pct, msg))

    # 5. Wrong GST / Tax code check
    if abs(inv["gst_rate"] - po["gst_rate"]) > 0.01:
        tax_delta = round(inv["subtotal"] * (inv["gst_rate"] - po["gst_rate"]) / 100.0, 2)
        tax_pct = round(inv["gst_rate"] - po["gst_rate"], 2)
        msg = f"Tax rate mismatch: invoice billed {int(inv['gst_rate'])}% ({inv['gst_code']}) vs PO {int(po['gst_rate'])}%."
        findings.append(("WRONG_TAX_CODE", tax_delta, tax_pct, msg))

    # 6. Payment terms check
    if inv["payment_terms"].strip().lower() != po["payment_terms"].strip().lower():
        msg = f"Payment terms mismatch: invoice states '{inv['payment_terms']}' vs PO '{po['payment_terms']}'."
        findings.append(("PAYMENT_TERMS_MISMATCH", 0.0, 0.0, msg))

    if not findings:
        return MatchException(
            invoice_id=inv["id"],
            invoice_number=inv["invoice_number"],
            vendor_id=inv["vendor_id"],
            vendor_name=vendor["name"],
            week=inv["week"],
            has_exception=False,
            exception_type="MATCHED",
            po_amount=po["total_amount"],
            grn_amount=round(grn_amt * (1 + po["gst_rate"] / 100.0), 2),
            invoice_amount=inv["total_amount"],
            delta_amount=0.0,
            delta_pct=0.0,
            summary="Clean 3-way match across PO, GRN, and Invoice within tolerance.",
            evidence={
                "po_number": po["po_number"],
                "grn_number": grn["grn_number"] if grn else None,
                "po_qty": po_qty,
                "grn_qty": grn_qty,
                "inv_qty": inv_qty,
            },
        )

    # Prioritize PRICE_MISMATCH if large unit spike + wrong tax, else first detected
    primary = findings[0]
    for f in findings:
        if f[0] == "PRICE_MISMATCH" and abs(f[2]) >= 10.0:
            primary = f
            break
    secondary = [f[0] for f in findings if f[0] != primary[0]]

    return MatchException(
        invoice_id=inv["id"],
        invoice_number=inv["invoice_number"],
        vendor_id=inv["vendor_id"],
        vendor_name=vendor["name"],
        week=inv["week"],
        has_exception=True,
        exception_type=primary[0],
        secondary_exceptions=secondary,
        po_amount=po["total_amount"],
        grn_amount=round(grn_amt * (1 + po["gst_rate"] / 100.0), 2),
        invoice_amount=inv["total_amount"],
        delta_amount=primary[1],
        delta_pct=primary[2],
        summary=" ".join(f[3] for f in findings),
        evidence={
            "po_number": po["po_number"],
            "grn_number": grn["grn_number"] if grn else None,
            "po_qty": po_qty,
            "grn_qty": grn_qty,
            "inv_qty": inv_qty,
            "po_unit_price": po_unit_price,
            "inv_unit_price": inv_unit_price,
            "freight_surcharge": inv["freight_surcharge"],
            "po_gst_rate": po["gst_rate"],
            "inv_gst_rate": inv["gst_rate"],
            "po_terms": po["payment_terms"],
            "inv_terms": inv["payment_terms"],
            "partial_matches_grn": (inv_qty == grn_qty and grn_qty < po_qty),
            "overbilled_vs_grn": (inv_qty > grn_qty),
        },
    )
