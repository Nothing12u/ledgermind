# LedgerMind — Accounts Payable Exceptions Agent Powered by Hindsight Memory

> Built for **HackwithHyderabad 4.0** · Theme: *"AI Agents That Learn Using Hindsight"*

## The Problem
Accounts Payable (AP) teams lose thousands of hours every month manually reviewing 3-way match exceptions (PO vs. Goods Receipt vs. Invoice): recurring 2–4% freight surcharges approved by managers, repeated vendor GST misclassifications, duplicate cycle-close invoices, and partial deliveries. Stateless AI agents have no institutional memory—they treat every recurring quirk as brand new and **escalate every exception to a human**.

## The Solution: LedgerMind
**LedgerMind** pairs a deterministic 3-way invoice matcher (`app/matcher.py`) with **Hindsight Memory** (`app/memory.py`) and **Groq LLM reasoning** (`app/llm.py`) so the agent actually *learns* from past AP clerk decisions over time:
- **Week 1 (Cold Start):** Hindsight bank is empty → LedgerMind safely escalates exceptions and retains human resolutions.
- **Week 2 (Pattern Learning):** Recalls consistent vendor resolutions (≥2 consistent memories & ≥0.80 confidence) → begins auto-resolving freight surcharges, rejecting duplicates, and holding GST errors.
- **Week 3 (Autonomy + Anomaly Guard):** Auto-handles known patterns at high accuracy while **catching novel outliers** (e.g., a 16.5% freight surcharge from a vendor that historically charges 2–4%) and flagging them `SUSPICIOUS`.

## Architecture

```mermaid
flowchart LR
    INV["Incoming Invoice + PO + GRN (SQLite)"] --> MATCH["app/matcher.py: Deterministic 3-Way Match"]
    MATCH -->|Clean Match| AUTO["AUTO_RESOLVE"]
    MATCH -->|Structured Exception| RECALL["app/memory.py: Hindsight recall()"]
    RECALL --> GUARD{"Anomaly or <2 Memories?"}
    GUARD -->|Novel Outlier| SUSP["Flag SUSPICIOUS + ESCALATE"]
    GUARD -->|>=2 Consistent Memories| LLM["app/llm.py: Groq GPT-OSS-120B / Qwen3-32B"]
    LLM -->|Confidence >= 0.8| ACT["AUTO_RESOLVE / REJECT / HOLD"]
    ACT --> UI["FastAPI + 4-Panel Dashboard"]
    SUSP --> HITL["Human AP Clerk Override"]
    HITL -->|Immediate Feedback| RETAIN["app/memory.py: Hindsight retain()"]
    RETAIN --> REFLECT["app/memory.py: Hindsight reflect() Vendor Insights"]
```

## Exactly How Hindsight Memory Is Used
All Hindsight SDK calls (`hindsight-client`) live in [`app/memory.py`](app/memory.py):
1. **`retain()`** — Called in `app/agent.py` (`process_week_batch` after human clerk review, and `submit_human_correction` immediately on any UI override). Stores natural-language exception + resolution + approver + percentage delta + structured metadata/tags into Hindsight Cloud.
2. **`recall()`** — Called in `app/agent.py` (`evaluate_invoice`) before deciding any exception. Queries Hindsight by vendor, exception type, and situation summary, returning ranked memories shown directly in the UI **"Why?" Drawer**. Controlled by `MEMORY_ENABLED` for live ON/OFF comparison.
3. **`reflect()`** — Called in `app/agent.py` (`process_week_batch`, `submit_human_correction`) and `app/main.py` (`POST /api/vendors/{vendor_id}/reflect`) to synthesize vendor-level policies displayed in the **Memory Explorer** panel.

See [docs/HINDSIGHT_USAGE.md](docs/HINDSIGHT_USAGE.md) for the full memory design deep dive.

## Setup (Under 5 Commands)

```powershell
pip install -r requirements.txt
copy .env.example .env          # Add GROQ_API_KEY and HINDSIGHT_API_KEY
python -m app.seed              # Seeds 25 vendors, 300 INR invoices across Weeks 1-3
python scripts/smoke_test.py    # Runs Memory OFF vs ON benchmark & writes data/results.json
uvicorn app.main:app --reload   # Opens dashboard at http://127.0.0.1:8000
```

## Demo Script & Screenshots
- Narration script for the 90-second video: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)
- *Screenshot placeholder 1:* `docs/screenshots/dashboard-learning-curve.png` — Learning Curve (Week 1 → Week 3, Memory ON vs OFF) + Side-by-Side comparison.
- *Screenshot placeholder 2:* `docs/screenshots/why-drawer-memories.png` — Exception Inbox with `"Why?"` drawer showing recalled Hindsight memories.
- *Screenshot placeholder 3:* `docs/screenshots/memory-explorer-anomaly.png` — Vendor Memory Explorer + Week 3 `SUSPICIOUS` anomaly alert.

## Why This Matters (Impact)
Mid-market and enterprise AP teams process thousands of invoices per month, where 15–30% hit minor 3-way match exceptions. By remembering *vendor-specific* institutional knowledge instead of hardcoding brittle ERP rules, **LedgerMind** eliminates repetitive escalations while maintaining strict auditability (`Why?` drawer) and safety guardrails (≥2 consistent memories + novel outlier escalation).
