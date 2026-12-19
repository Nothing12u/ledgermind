"""Deterministic synthetic data generator for LedgerMind.

Generates 25 realistic Indian & global vendors with hidden behavior profiles,
Purchase Orders, Goods Receipts, ~300 Invoices across Weeks 1-3 in INR,
ground-truth resolutions, and past AP clerk human resolution records.
Run with: python -m app.seed
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from typing import Any

from app.db import db_session, init_db

RANDOM_SEED = 42

# Hidden vendor profiles drive recurring AP exception patterns.
# (id, name, gstin, category, payment_terms, city, profile_type, profile_note, default_approver)
VENDOR_SPECS: list[tuple[str, str, str, str, str, str, str, str, str]] = [
    # 1. Freight surcharge (2-4% routinely approved by named manager)
    ("V01", "Bharat Forge Logistics Pvt Ltd", "27AABCB1234F1Z5", "Logistics & Components", "Net 30", "Pune",
     "freight_surcharge", "Routinely adds 2-4% freight surcharge approved by R. Sharma", "R. Sharma"),
    ("V02", "Tata Precision Components Ltd", "27AAACT2727Q1ZW", "Precision Hardware", "Net 30", "Jamshedpur",
     "freight_surcharge", "Routinely adds 2.5-3.8% express freight approved by R. Sharma", "R. Sharma"),
    ("V03", "Indo-Nippon Bearings Co", "29AAACI4412M1Z2", "Industrial Bearings", "Net 45", "Bengaluru",
     "freight_surcharge", "Adds 2-4% insured transit freight approved by M. Iyer", "M. Iyer"),
    ("V04", "Schenker India Freight Services", "07AAACS8819K1Z8", "Freight Forwarding", "Net 30", "Gurugram",
     "freight_surcharge", "Adds 2-3.5% fuel & freight surcharge approved by M. Iyer", "M. Iyer"),

    # 2. Wrong GST code / rate
    ("V05", "Shree Ganesh Packaging Works", "24AABCS5510L1Z1", "Packaging Materials", "Net 30", "Ahmedabad",
     "wrong_gst", "Repeatedly bills 12% GST (HSN 4819) instead of PO 18% GST", "A. Deshmukh"),
    ("V06", "Kalyani Electricals & Switchgear", "27AAACK9012R1Z4", "Electrical Equipment", "Net 45", "Pune",
     "wrong_gst", "Occasionally bills 5% GST instead of 18% GST on industrial panels", "A. Deshmukh"),
    ("V07", "Apex Lab & Cleanroom Supplies", "36AABCA3190N1Z9", "Lab Consumables", "Net 30", "Hyderabad",
     "wrong_gst", "Bills 28% luxury GST instead of 18% on lab glassware", "K. Reddy"),
    ("V08", "Delta Cloud Solutions India", "29AAACD7721P1Z3", "IT Infrastructure", "Net 30", "Bengaluru",
     "wrong_gst", "Inter-state IGST vs CGST/SGST tax code mismatch", "K. Reddy"),

    # 3. Duplicate invoices after month-end / cycle close
    ("V09", "Metro Office Mart Pvt Ltd", "07AABCM6123D1Z7", "Office Supplies", "Net 15", "New Delhi",
     "duplicate_invoice", "Frequently re-submits duplicate invoices at cycle close", "N. Kapoor"),
    ("V10", "FastTrack Express Couriers", "27AAACF4920E1Z6", "Courier Services", "Net 15", "Mumbai",
     "duplicate_invoice", "Auto-billing system occasionally sends duplicate PDF invoices", "N. Kapoor"),
    ("V11", "Nimbus SaaS India Pvt Ltd", "29AABCN8340G1Z2", "Software Subscriptions", "Net 30", "Bengaluru",
     "duplicate_invoice", "Sends duplicate renewal invoices with -DUP suffix or re-numbered ref", "S. Menon"),

    # 4. Partial shipments / GRN quantity mismatches
    ("V12", "Jindal Alloy & Steel Corp", "06AAACJ1109H1Z5", "Raw Materials", "Net 45", "Hisar",
     "partial_shipment", "Ships 75-85% of PO quantity and bills only delivered quantity", "V. Kulkarni"),
    ("V13", "Bosch Rexroth India Ltd", "24AAACB7731J1Z8", "Hydraulics", "Net 45", "Sanand",
     "partial_shipment", "Splits large POs into partial deliveries matching GRN", "V. Kulkarni"),
    ("V14", "Larsen Industrial Valves", "27AAACL3901K1Z1", "Valves & Piping", "Net 60", "Chennai",
     "partial_shipment", "Delivers partial qty but sometimes bills full PO qty requiring credit note", "V. Kulkarni"),
    ("V15", "Honeywell Process Controls", "27AAACH6412M1Z4", "Automation Sensors", "Net 45", "Pune",
     "partial_shipment", "Ships partial batches matching GRN approved by V. Kulkarni", "V. Kulkarni"),

    # 5. Payment terms mismatch
    ("V16", "Siemens Healthcare India", "27AAACS1290B1Z9", "Medical & Diagnostics", "Net 45", "Mumbai",
     "payment_terms", "Prints Net 15 on invoice template despite Net 45 master contract", "P. Nair"),
    ("V17", "Zoho Enterprise Corp", "33AAACZ5512C1Z3", "Enterprise SaaS", "Net 30", "Chennai",
     "payment_terms", "Invoices state Due on Receipt despite Net 30 MSA", "P. Nair"),
    ("V18", "Reliance Polymer Resins", "24AAACR9921D1Z7", "Chemicals & Resins", "Net 60", "Vadodara",
     "payment_terms", "Invoice footer shows Net 30 instead of contracted Net 60", "P. Nair"),

    # 6. Missing PO (approved recurring retainers)
    ("V19", "Deloitte Advisory India LLP", "27AABCD8810E1Z2", "Advisory & Audit", "Net 30", "Mumbai",
     "missing_po", "Monthly compliance retainer under INR 2,50,000 without PO approved by S. Menon", "S. Menon"),
    ("V20", "AWS India Cloud Services", "29AABCA9014F1Z6", "Cloud Hosting", "Net 30", "Hyderabad",
     "missing_po", "Monthly cloud usage bill under INR 2,20,000 without PO approved by S. Menon", "S. Menon"),

    # 7. Clean vendors (baseline)
    ("V21", "Infosys BPM Services Ltd", "29AAACI1198L1Z5", "Managed Services", "Net 45", "Bengaluru",
     "clean", "Consistently clean 3-way matches", "System"),
    ("V22", "Wipro Lighting & Commercial", "29AAACW4419M1Z1", "Facility Lighting", "Net 30", "Bengaluru",
     "clean", "Consistently clean 3-way matches", "System"),
    ("V23", "HCLTech Infra Services", "09AAACH7712N1Z4", "IT Support", "Net 45", "Noida",
     "clean", "Consistently clean 3-way matches", "System"),
    ("V24", "Godrej Interio Commercial", "27AAACG3301P1Z8", "Office Furniture", "Net 30", "Mumbai",
     "clean", "Consistently clean 3-way matches", "System"),
    ("V25", "Schneider Electric India", "29AAACS6612Q1Z2", "Power Backup", "Net 45", "Bengaluru",
     "clean", "Consistently clean 3-way matches", "System"),
]

CATALOG_ITEMS: dict[str, list[tuple[str, float, float]]] = {
    "Logistics & Components": [("Forged Axle Bracket", 4200.0, 18.0), ("CNC Machined Flange", 2850.0, 18.0)],
    "Precision Hardware": [("High-Tensile Fastener Kit", 1600.0, 18.0), ("Precision Shaft Sleeve", 5400.0, 18.0)],
    "Industrial Bearings": [("Tapered Roller Bearing", 3900.0, 18.0), ("Sealed Ball Bearing Set", 2100.0, 18.0)],
    "Freight Forwarding": [("Domestic Air Cargo Lot", 18500.0, 18.0), ("Container Drayage Slot", 24000.0, 18.0)],
    "Packaging Materials": [("Corrugated Export Carton", 145.0, 18.0), ("Shrink Pallet Wrap Roll", 880.0, 18.0)],
    "Electrical Equipment": [("3-Phase MCB Panel", 14500.0, 18.0), ("Industrial Contactor Unit", 3200.0, 18.0)],
    "Lab Consumables": [("Borosilicate Flask Pack", 2400.0, 18.0), ("Cleanroom Nitrile Case", 1950.0, 18.0)],
    "IT Infrastructure": [("Managed Rack Switch", 32000.0, 18.0), ("Fiber Patch Bundle", 4500.0, 18.0)],
    "Office Supplies": [("A4 Laser Paper Carton", 2200.0, 12.0), ("Toner Cartridge Pack", 5800.0, 18.0)],
    "Courier Services": [("Priority Parcel Batch", 6500.0, 18.0), ("Overnight Document Run", 3100.0, 18.0)],
    "Software Subscriptions": [("AP Automation Seat Pack", 15000.0, 18.0), ("Cloud Backup Tier", 22000.0, 18.0)],
    "Raw Materials": [("Cold Rolled Steel Coil", 58000.0, 18.0), ("Alloy Billet Bar", 34000.0, 18.0)],
    "Hydraulics": [("Hydraulic Solenoid Valve", 12800.0, 18.0), ("High-Pressure Hose Kit", 4600.0, 18.0)],
    "Valves & Piping": [("Stainless Gate Valve", 9400.0, 18.0), ("Flanged Check Valve", 7200.0, 18.0)],
    "Automation Sensors": [("PLC Pressure Transmitter", 16200.0, 18.0), ("Thermal Flow Sensor", 11500.0, 18.0)],
    "Medical & Diagnostics": [("Calibration Reagent Kit", 19500.0, 12.0), ("Diagnostic Probe Module", 41000.0, 18.0)],
    "Enterprise SaaS": [("CRM Enterprise License", 28000.0, 18.0), ("Analytics Add-on Pack", 14000.0, 18.0)],
    "Chemicals & Resins": [("HDPE Granule Bag", 8900.0, 18.0), ("Industrial Solvent Drum", 13200.0, 18.0)],
    "Advisory & Audit": [("Statutory Compliance Retainer", 165000.0, 18.0), ("GST Reconciliation Review", 95000.0, 18.0)],
    "Cloud Hosting": [("Production Compute Cluster", 145000.0, 18.0), ("Managed Postgres Storage", 48000.0, 18.0)],
    "Managed Services": [("Monthly BPO Operations", 85000.0, 18.0), ("Ticket Desk SLA Pack", 42000.0, 18.0)],
    "Facility Lighting": [("LED High-Bay Luminaire", 4800.0, 18.0), ("Smart Dimmer Controller", 3100.0, 18.0)],
    "IT Support": [("Endpoint Security Seat", 1800.0, 18.0), ("On-Site Support Block", 36000.0, 18.0)],
    "Office Furniture": [("Ergonomic Task Chair", 11500.0, 18.0), ("Modular Workstation Desk", 24000.0, 18.0)],
    "Power Backup": [("Online UPS 10kVA Module", 64000.0, 18.0), ("Battery Bank Rack", 29000.0, 18.0)],
}


def _round2(val: float) -> float:
    return round(val, 2)


def seed_database(reset: bool = True) -> dict[str, Any]:
    """Populate SQLite with deterministic synthetic vendors, POs, GRNs, invoices, and human logs."""
    rng = random.Random(RANDOM_SEED)
    init_db(reset=reset)

    base_date = date(2026, 11, 2)  # Monday of Week 1
    po_counter = 1001
    grn_counter = 5001
    inv_counter = 9001

    vendors_rows = []
    po_rows = []
    grn_rows = []
    invoice_rows = []
    human_log_rows = []

    # Track previously created clean/base invoices for duplicate_invoice generation
    vendor_last_invoice: dict[str, dict[str, Any]] = {}

    for v in VENDOR_SPECS:
        vendors_rows.append(v[:8])

    # Build ~300 invoices: 12 invoices per vendor (4 per week * 3 weeks = 300 total)
    # Deliberate Week 3 anomalies on specific vendors to showcase novel anomaly detection.
    week3_anomalies = {
        "V01": "extreme_freight",       # 16.5% surcharge instead of usual 2-4%
        "V05": "extreme_gst_spike",     # Wrong unit price +22% + wrong GST
        "V12": "overbill_qty",          # Bills 140% of PO quantity
        "V19": "high_no_po",            # Missing PO retainer INR 6,80,000 vs usual < 2.5L
        "V21": "clean_vendor_double",   # Clean vendor suddenly submits inflated +18% invoice
    }

    with db_session() as conn:
        conn.executemany(
            """
            INSERT INTO vendors (id, name, gstin, category, payment_terms, city, profile_type, profile_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            vendors_rows,
        )

        for week in (1, 2, 3):
            week_start = base_date + timedelta(days=(week - 1) * 7)

            for v_idx, v in enumerate(VENDOR_SPECS):
                vid, vname, gstin, category, v_terms, city, profile_type, _note, approver = v
                items_pool = CATALOG_ITEMS[category]

                for slot in range(4):  # 4 invoices per vendor per week => 25 * 4 * 3 = 300 invoices
                    inv_date = week_start + timedelta(days=rng.randint(0, 5))
                    po_date = inv_date - timedelta(days=rng.randint(7, 14))
                    exp_deliv = po_date + timedelta(days=5)

                    item_name, unit_price, gst_rate = items_pool[(slot + week) % len(items_pool)]
                    qty = rng.choice([5, 8, 10, 12, 15, 20]) if unit_price < 50000 else rng.choice([1, 2, 3])
                    po_subtotal = _round2(qty * unit_price)
                    po_tax = _round2(po_subtotal * gst_rate / 100.0)
                    po_total = _round2(po_subtotal + po_tax)

                    po_num = f"PO-2026-{po_counter}"
                    po_counter += 1
                    grn_num = f"GRN-2026-{grn_counter}"
                    grn_counter += 1
                    inv_id = f"INV-W{week}-{inv_counter}"
                    inv_num = f"{vid[:3]}/{26}/{inv_counter}"
                    inv_counter += 1

                    po_items = [{"description": item_name, "qty": qty, "unit_price": unit_price, "line_total": po_subtotal}]

                    # Determine scenario for this invoice slot
                    is_anomaly = 0
                    is_duplicate = 0
                    duplicate_of = None
                    freight_surcharge = 0.0
                    inv_terms = v_terms
                    inv_gst_rate = gst_rate
                    inv_gst_code = f"GST-{int(gst_rate)}"
                    inv_qty = qty
                    inv_unit_price = unit_price
                    grn_qty = qty
                    create_po = True

                    # Ground truth defaults (clean)
                    gt_action = "AUTO_RESOLVE"
                    gt_reason = "Exact 3-way match within tolerance."
                    gt_approver = "System"
                    human_action = "APPROVE_WITH_NOTE"
                    exc_type_for_log = "NONE"
                    delta_amt = 0.0
                    delta_pct = 0.0

                    # Slots 0, 1, 2 trigger vendor behavior patterns; slot 3 is clean (or anomaly in Week 3)
                    is_pattern_slot = slot in (0, 1, 2)
                    trigger_anomaly = (week == 3 and slot == 3 and vid in week3_anomalies)

                    if trigger_anomaly:
                        is_anomaly = 1
                        anom = week3_anomalies[vid]
                        if anom == "extreme_freight":
                            freight_surcharge = _round2(po_subtotal * 0.165)
                            delta_amt = freight_surcharge
                            delta_pct = 16.5
                            gt_action = "ESCALATE"
                            gt_reason = "Novel anomaly: 16.5% freight surcharge far exceeds historical 2-4% pattern."
                            gt_approver = "VP Finance"
                            exc_type_for_log = "PRICE_MISMATCH"
                            human_action = "HOLD"
                        elif anom == "extreme_gst_spike":
                            inv_unit_price = _round2(unit_price * 1.22)
                            inv_gst_rate = 12.0
                            inv_gst_code = "GST-12"
                            delta_amt = _round2(po_subtotal * 0.22)
                            delta_pct = 22.0
                            gt_action = "ESCALATE"
                            gt_reason = "Novel anomaly: +22% unit price spike combined with wrong GST rate."
                            gt_approver = "Finance Controller"
                            exc_type_for_log = "PRICE_MISMATCH"
                            human_action = "REJECT"
                        elif anom == "overbill_qty":
                            inv_qty = int(round(qty * 1.4)) + 1
                            delta_amt = _round2((inv_qty - qty) * unit_price)
                            delta_pct = _round2(((inv_qty - qty) / qty) * 100.0)
                            gt_action = "ESCALATE"
                            gt_reason = "Novel anomaly: invoiced quantity exceeds PO and GRN by >40%."
                            gt_approver = "Operations Head"
                            exc_type_for_log = "QUANTITY_MISMATCH"
                            human_action = "REJECT"
                        elif anom == "high_no_po":
                            create_po = False
                            inv_unit_price = 680000.0
                            inv_qty = 1
                            delta_amt = 680000.0
                            delta_pct = 100.0
                            gt_action = "ESCALATE"
                            gt_reason = "Novel anomaly: missing PO invoice of INR 6,80,000 exceeds INR 2,50,000 retainer cap."
                            gt_approver = "CFO"
                            exc_type_for_log = "MISSING_PO"
                            human_action = "HOLD"
                        elif anom == "clean_vendor_double":
                            inv_unit_price = _round2(unit_price * 1.18)
                            delta_amt = _round2(po_subtotal * 0.18)
                            delta_pct = 18.0
                            gt_action = "ESCALATE"
                            gt_reason = "Novel anomaly: historically clean vendor billed +18% over PO unit price."
                            gt_approver = "Finance Controller"
                            exc_type_for_log = "PRICE_MISMATCH"
                            human_action = "HOLD"

                    elif is_pattern_slot:
                        if profile_type == "freight_surcharge":
                            pct = round(rng.uniform(2.1, 3.8), 2)
                            freight_surcharge = _round2(po_subtotal * pct / 100.0)
                            delta_amt = freight_surcharge
                            delta_pct = pct
                            gt_action = "AUTO_RESOLVE"
                            gt_reason = f"Freight surcharge of {pct}% is within vendor's recurring 2-4% pattern approved by {approver}."
                            gt_approver = approver
                            exc_type_for_log = "PRICE_MISMATCH"
                            human_action = "APPROVE_WITH_NOTE"

                        elif profile_type == "wrong_gst":
                            wrong_rate = 12.0 if gst_rate == 18.0 else 18.0
                            if vid == "V06":
                                wrong_rate = 5.0
                            elif vid == "V07":
                                wrong_rate = 28.0
                            inv_gst_rate = wrong_rate
                            inv_gst_code = f"GST-{int(wrong_rate)}"
                            delta_amt = _round2(po_subtotal * (wrong_rate - gst_rate) / 100.0)
                            delta_pct = _round2(wrong_rate - gst_rate)
                            gt_action = "HOLD"
                            gt_reason = f"Recurring GST rate mismatch ({int(wrong_rate)}% billed vs {int(gst_rate)}% on PO); hold for revised GST invoice."
                            gt_approver = approver
                            exc_type_for_log = "WRONG_TAX_CODE"
                            human_action = "REQUEST_CREDIT_NOTE"

                        elif profile_type == "duplicate_invoice":
                            if slot in (1, 2) and vid in vendor_last_invoice:
                                prev = vendor_last_invoice[vid]
                                is_duplicate = 1
                                duplicate_of = prev["invoice_number"]
                                inv_num = f"{prev['invoice_number']}-DUP" if slot == 1 else prev["invoice_number"]
                                item_name = prev["item_name"]
                                inv_qty = prev["qty"]
                                inv_unit_price = prev["unit_price"]
                                po_num = prev["po_number"]
                                po_subtotal = prev["po_subtotal"]
                                po_tax = prev["po_tax"]
                                po_total = prev["po_total"]
                                inv_gst_rate = prev["gst_rate"]
                                inv_gst_code = f"GST-{int(inv_gst_rate)}"
                                create_po = False  # reuse previous PO
                                delta_amt = prev["total_amount"]
                                delta_pct = 100.0
                                gt_action = "REJECT"
                                gt_reason = f"Duplicate of {duplicate_of} from recurring cycle-close re-submission vendor."
                                gt_approver = approver
                                exc_type_for_log = "DUPLICATE_INVOICE"
                                human_action = "REJECT"

                        elif profile_type == "partial_shipment":
                            ratio = rng.choice([0.75, 0.8])
                            grn_qty = max(1, int(round(qty * ratio)))
                            if vid == "V14" and slot == 2:
                                # V14 bills full PO qty despite partial GRN -> HOLD
                                inv_qty = qty
                                delta_amt = _round2((qty - grn_qty) * unit_price)
                                delta_pct = _round2(((qty - grn_qty) / qty) * 100.0)
                                gt_action = "HOLD"
                                gt_reason = f"Billed {qty} units against partial GRN of {grn_qty}; hold for credit note."
                                gt_approver = approver
                                exc_type_for_log = "QUANTITY_MISMATCH"
                                human_action = "REQUEST_CREDIT_NOTE"
                            else:
                                # Bills only delivered qty matching GRN -> AUTO_RESOLVE
                                inv_qty = grn_qty
                                delta_amt = _round2((grn_qty - qty) * unit_price)
                                delta_pct = _round2(((grn_qty - qty) / qty) * 100.0)
                                gt_action = "AUTO_RESOLVE"
                                gt_reason = f"Partial shipment ({grn_qty}/{qty}) matches GRN; vendor routinely split-bills delivered qty."
                                gt_approver = approver
                                exc_type_for_log = "QUANTITY_MISMATCH"
                                human_action = "APPROVE_WITH_NOTE"

                        elif profile_type == "payment_terms":
                            inv_terms = "Net 15" if v_terms != "Net 15" else "Due on Receipt"
                            gt_action = "AUTO_RESOLVE"
                            gt_reason = f"Invoice shows {inv_terms}; master MSA enforces {v_terms} per {approver}."
                            gt_approver = approver
                            exc_type_for_log = "PAYMENT_TERMS_MISMATCH"
                            human_action = "APPROVE_WITH_NOTE"

                        elif profile_type == "missing_po":
                            create_po = False
                            inv_qty = 1
                            inv_unit_price = _round2(rng.uniform(115000.0, 210000.0))
                            delta_amt = inv_unit_price
                            delta_pct = 100.0
                            gt_action = "AUTO_RESOLVE"
                            gt_reason = f"Recurring monthly retainer under INR 2,50,000 without PO approved by {approver}."
                            gt_approver = approver
                            exc_type_for_log = "MISSING_PO"
                            human_action = "APPROVE_WITH_NOTE"

                    if create_po:
                        po_rows.append((
                            po_num, vid, po_date.isoformat(), exp_deliv.isoformat(),
                            v_terms, "INR", gst_rate, po_subtotal, po_tax, po_total,
                            json.dumps(po_items), "OPEN",
                        ))
                        grn_subtotal = _round2(grn_qty * unit_price)
                        grn_items = [{"description": item_name, "qty_received": grn_qty, "unit_price": unit_price}]
                        grn_rows.append((
                            grn_num, po_num, vid, (exp_deliv + timedelta(days=1)).isoformat(),
                            json.dumps(grn_items), grn_subtotal,
                            "Partial receipt" if grn_qty < qty else "Full receipt",
                        ))

                    inv_subtotal = _round2(inv_qty * inv_unit_price)
                    inv_tax = _round2((inv_subtotal + freight_surcharge) * inv_gst_rate / 100.0)
                    inv_total = _round2(inv_subtotal + freight_surcharge + inv_tax)
                    inv_items = [{"description": item_name, "qty": inv_qty, "unit_price": inv_unit_price, "line_total": inv_subtotal}]

                    due_days = 15 if "15" in inv_terms else (0 if "Receipt" in inv_terms else (60 if "60" in inv_terms else 30))
                    due_date = inv_date + timedelta(days=due_days)

                    used_po = po_num if (create_po or is_duplicate) else None
                    invoice_rows.append((
                        inv_id, inv_num, used_po, vid, week, inv_date.isoformat(), due_date.isoformat(),
                        inv_terms, inv_gst_code, inv_gst_rate, inv_subtotal, freight_surcharge,
                        inv_tax, inv_total, json.dumps(inv_items), is_duplicate, duplicate_of,
                        gt_action, gt_reason, gt_approver, is_anomaly, 0,
                    ))

                    if not is_duplicate and create_po:
                        vendor_last_invoice[vid] = {
                            "invoice_number": inv_num,
                            "po_number": po_num,
                            "item_name": item_name,
                            "qty": inv_qty,
                            "unit_price": inv_unit_price,
                            "po_subtotal": po_subtotal,
                            "po_tax": po_tax,
                            "po_total": po_total,
                            "gst_rate": gst_rate,
                            "total_amount": inv_total,
                        }

                    if exc_type_for_log != "NONE":
                        human_log_rows.append((
                            inv_id, vid, exc_type_for_log, delta_amt, delta_pct,
                            human_action, gt_approver, gt_reason,
                            (inv_date + timedelta(days=2)).isoformat(), week,
                        ))

        conn.executemany(
            """
            INSERT INTO purchase_orders
            (po_number, vendor_id, po_date, expected_delivery, payment_terms, currency,
             gst_rate, subtotal, tax_amount, total_amount, line_items_json, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            po_rows,
        )
        conn.executemany(
            """
            INSERT INTO goods_receipts
            (grn_number, po_number, vendor_id, receipt_date, received_items_json, subtotal_received, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            grn_rows,
        )
        conn.executemany(
            """
            INSERT INTO invoices
            (id, invoice_number, po_number, vendor_id, week, invoice_date, due_date,
             payment_terms, gst_code, gst_rate, subtotal, freight_surcharge, tax_amount,
             total_amount, line_items_json, is_duplicate, duplicate_of,
             ground_truth_action, ground_truth_reason, ground_truth_approver, is_anomaly, processed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            invoice_rows,
        )
        conn.executemany(
            """
            INSERT INTO human_resolutions
            (invoice_id, vendor_id, exception_type, delta_amount, delta_pct,
             action, approver, note, resolved_at, week)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            human_log_rows,
        )

    return {
        "vendors": len(vendors_rows),
        "purchase_orders": len(po_rows),
        "goods_receipts": len(grn_rows),
        "invoices": len(invoice_rows),
        "human_resolutions": len(human_log_rows),
    }


if __name__ == "__main__":
    summary = seed_database(reset=True)
    print("Seeded LedgerMind database:", json.dumps(summary, indent=2))
