# LedgerMind — 90-Second Demo Video Script

**0:00 – 0:15 | The Problem & Side-by-Side Hook**
- *Screen:* LedgerMind dashboard open at `http://127.0.0.1:8000`.
- *Narration:* "Meet LedgerMind, an Accounts Payable Exceptions Agent powered by Hindsight Memory. Normally, when a vendor adds a 3% freight surcharge to an invoice, a stateless AI agent has no context—it escalates every single exception to a human."

**0:15 – 0:35 | Run 60s Demo Mode (Week 1 → Week 2 → Week 3)**
- *Action:* Click **▶ Run 60s Demo Mode**.
- *Narration:* "Watch what happens across 300 realistic INR invoices over three weeks. In **Week 1**, the Hindsight memory bank is empty, so LedgerMind safely escalates exceptions and **retains** the AP clerk's resolutions. By **Week 2**, it **recalls** those past approvals and starts auto-resolving recurring freight surcharges, holding wrong-GST bills, and rejecting month-end duplicates. Look at the Learning Curve—auto-resolve rate jumps from 0% without memory to over 85% by Week 3."

**0:35 – 0:55 | Making Memory Visible ("Why?" Drawer + Side-by-Side)**
- *Action:* In **Panel 4 (Side-by-Side)**, click **Compare Now** on a Week 3 `Bharat Forge Logistics` invoice. Then in **Panel 1 (Inbox)**, click **Why?** on an `AUTO_RESOLVE` row.
- *Narration:* "Side-by-side on the exact same invoice: without memory, it escalates; with Hindsight memory, it auto-resolves at 95%+ confidence. Clicking **Why?** shows the exact recalled memories and named manager (`R. Sharma`) it relied on."

**0:55 – 1:15 | Novel Anomaly Guardrail**
- *Action:* Filter Inbox to **Suspicious Outliers Only** and open the Week 3 `Bharat Forge` `16.5%` surcharge invoice (or `Deloitte ₹6,80,000` retainer).
- *Narration:* "Crucially, memory doesn't make the agent blind. When the same vendor suddenly slips in a 16.5% surcharge—way outside their remembered 2–4% pattern—LedgerMind flags it **SUSPICIOUS** and escalates it."

**1:15 – 1:30 | Memory Explorer & Human-in-the-Loop**
- *Action:* Scroll to **Panel 3 (Memory Explorer)** showing `reflect()` vendor insights, and click **Approve** on an escalated item.
- *Narration:* "Hindsight's `reflect()` synthesizes per-vendor policies automatically, and any human click in the inbox is immediately retained so the same mistake is never repeated. That's LedgerMind."
