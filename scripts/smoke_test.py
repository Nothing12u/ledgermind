"""End-to-end smoke test for LedgerMind.

Runs Weeks 1-3 with Memory OFF vs Memory ON, prints a benchmark table,
saves data/results.json for the UI Learning Curve, and verifies FastAPI routes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import RESULTS_PATH, app  # noqa: E402
from app.seed import seed_database  # noqa: E402


def main() -> int:
    print("1. Seeding deterministic synthetic AP dataset (25 vendors, 300 invoices)...")
    seed_summary = seed_database(reset=True)
    print(f"   Seeded: {seed_summary}")

    client = TestClient(app)

    print("2. Checking /api/status...")
    st = client.get("/api/status")
    assert st.status_code == 200, f"/api/status failed: {st.text}"

    print("3. Running full 3-week Memory OFF vs Memory ON benchmark via /api/demo/run...")
    demo = client.post("/api/demo/run")
    assert demo.status_code == 200, f"/api/demo/run failed: {demo.text}"
    payload = demo.json()

    off_batches = payload["memory_off_batches"]
    on_batches = payload["memory_on_batches"]
    metrics = payload["metrics"]

    print("\n=== LedgerMind Benchmark: Memory OFF vs Memory ON ===")
    header = f"{'Week':<6} | {'Mode':<11} | {'Exc':>4} | {'Auto-Resolve':>12} | {'Accuracy':>9} | {'Avoided':>7} | {'Suspicious':>10}"
    print(header)
    print("-" * len(header))
    for off, on in zip(off_batches, on_batches):
        print(
            f"W{off['week']:<5} | {'Memory OFF':<11} | {off['exceptions_count']:>4} | "
            f"{off['auto_resolve_rate']:>11.1f}% | {off['accuracy']:>8.1f}% | "
            f"{off['escalations_avoided']:>7} | {off['suspicious_flagged']:>10}"
        )
        print(
            f"W{on['week']:<5} | {'Memory ON':<11} | {on['exceptions_count']:>4} | "
            f"{on['auto_resolve_rate']:>11.1f}% | {on['accuracy']:>8.1f}% | "
            f"{on['escalations_avoided']:>7} | {on['suspicious_flagged']:>10}"
        )

    totals = metrics["totals"]
    print(
        f"\nTotals (Memory ON): Auto-Resolve={totals['memory_on_auto_resolve_rate']}% "
        f"(vs {totals['memory_off_auto_resolve_rate']}% OFF), "
        f"Accuracy={totals['memory_on_accuracy']}%, "
        f"Escalations Avoided={totals['escalations_avoided']}, "
        f"Suspicious Outliers Caught={totals['suspicious_caught']}"
    )

    assert RESULTS_PATH.exists(), "data/results.json was not written"
    assert totals["memory_on_auto_resolve_rate"] > totals["memory_off_auto_resolve_rate"], (
        "Expected Memory ON to beat Memory OFF on auto-resolve rate"
    )
    assert totals["suspicious_caught"] >= 3, "Expected Week 3 suspicious anomalies to be caught"

    print("4. Verifying Side-by-Side /api/compare, /api/decisions, /api/vendors/insights, and HITL /correct...")
    cmp_res = client.post("/api/compare", json={})
    assert cmp_res.status_code == 200, f"/api/compare failed: {cmp_res.text}"
    cmp_data = cmp_res.json()
    assert cmp_data["without_memory"]["agent_decision"] == "ESCALATE"
    assert cmp_data["with_memory"]["agent_decision"] == "AUTO_RESOLVE"

    dec_res = client.get("/api/decisions?week=3&memory_enabled=1")
    assert dec_res.status_code == 200 and dec_res.json()["count"] > 0

    first_dec_id = dec_res.json()["decisions"][0]["id"]
    corr_res = client.post(
        f"/api/decisions/{first_dec_id}/correct",
        json={"action": "AUTO_RESOLVE", "approver": "SmokeTest", "note": "Verified HITL retain"},
    )
    assert corr_res.status_code == 200, f"/correct failed: {corr_res.text}"

    ins_res = client.get("/api/vendors/insights")
    assert ins_res.status_code == 200 and len(ins_res.json()["vendors"]) == 25

    print("5. Re-running /api/demo/run so clean benchmark state is persisted for UI...")
    demo2 = client.post("/api/demo/run")
    assert demo2.status_code == 200

    print("\nALL SMOKE CHECKS PASSED! Saved benchmark to", RESULTS_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
