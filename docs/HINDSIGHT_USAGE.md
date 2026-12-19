# LedgerMind — Hindsight Memory Design (`HINDSIGHT_USAGE.md`)

LedgerMind uses **Hindsight** (`hindsight-client` against Hindsight Cloud) as its institutional memory layer so the Accounts Payable agent evolves across Weeks 1, 2, and 3 without retraining or hardcoded vendor rules.

## 1. Memory Architecture & Isolation
All Hindsight SDK calls are encapsulated in `app/memory.py`:
- **Client:** `Hindsight(base_url=HINDSIGHT_API_URL, api_key=HINDSIGHT_API_KEY)`
- **Bank ID:** `HINDSIGHT_BANK_ID` (default `ledgermind-ap-prod`; demo resets rotate the generation suffix so Week 1 cold-start behavior is cleanly reproducible).
- **Resilience:** Every `retain`, `recall`, and `reflect` call is mirrored to a local SQLite table (`local_memory_fallback`). If Hindsight Cloud is unconfigured or transiently unreachable, LedgerMind gracefully falls back and displays a warning banner in the UI.
- **Before/After Toggle:** `MEMORY_ENABLED` (`true`/`false`) disables `recall()` and `reflect()` cleanly so the exact same pipeline can be benchmarked with and without memory.

## 2. How Each Core Operation Is Used

| Operation | Where Called | Purpose | Payload / Query |
|---|---|---|---|
| **`retain()`** | `app/agent.py` (`process_week_batch`, `submit_human_correction`) | Persists human-confirmed resolutions as structured experience | Natural-language narrative + `vendor_id`, `exception_type`, `delta_pct`, `resolution`, `approver`, `outcome`, tags `vendor:<id>`, `exc:<type>` |
| **`recall()`** | `app/agent.py` (`evaluate_invoice`) | Retrieves relevant past cases before deciding an exception | Query combining vendor name/ID, exception type, and 3-way match summary; filtered to the active vendor |
| **`reflect()`** | `app/agent.py` & `app/main.py` (`/api/vendors/{id}/reflect`) | Synthesizes vendor-level AP policy & tolerance ranges | Prompt asking Hindsight to summarize recurring exception patterns, typical percentage ranges, and named approvers |

## 3. Decision & Anomaly Guardrails
1. **Cold-Start Safety (Week 1):** If `recall()` returns `< 2` consistent resolutions for the exact `exception_type`, the agent **must** `ESCALATE`.
2. **Confidence Gate (Week 2–3):** Auto-resolving (`AUTO_RESOLVE`, `REJECT`, or `HOLD`) requires `confidence >= 0.80` AND `>= 2` consistent past resolutions.
3. **Novel Anomaly Detection:** Even with rich memory, `evaluate_invoice()` compares the current invoice delta against recalled history. If a freight vendor that historically charges `2–4%` suddenly bills `16.5%`, or a monthly retainer without a PO jumps from `₹1.8L` to `₹6.8L`, or a partial-shipment vendor over-bills above GRN, LedgerMind flags `SUSPICIOUS` and forces `ESCALATE`.
4. **Human-in-the-Loop (HITL):** Clicking Approve / Hold / Reject in the UI Inbox immediately calls `retain()` + `reflect()`, ensuring human corrections take effect on the very next invoice.
