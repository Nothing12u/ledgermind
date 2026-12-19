# LedgerMind – Build Progress

## Phase Checklist
- [x] Phase 0 – Scaffold (folders, requirements.txt, .env.example, db.py, PROGRESS.md)
- [x] Phase 1 – Realistic synthetic data (app/seed.py: 25 vendors, 300 invoices across 3 weeks, 263 POs/GRNs, 176 human resolutions)
- [x] Phase 2 – Deterministic matcher (app/matcher.py: 3-way match with tolerance rules, structured exceptions)
- [x] Phase 3 – Memory layer (app/memory.py: Hindsight Cloud retain/recall/reflect + local resilient fallback & MEMORY_ENABLED toggle)
- [x] Phase 4 – Agent & LLM (app/llm.py, app/agent.py: Groq GPT-OSS-120B / Qwen3-32B with retries, JSON fallback, confidence & >=2 memory rule, anomaly detection, HITL retain)
- [x] Phase 5 – API + UI (app/main.py, static/index.html: FastAPI endpoints + 4-panel dashboard + 60s Demo Mode)
- [x] Phase 6 – Evaluation + polish (scripts/smoke_test.py, README.md, docs/HINDSIGHT_USAGE.md, docs/DEMO_SCRIPT.md)

## Key Decisions
- Project root: `C:\Users\anwar\.gemini\antigravity\scratch\ledgermind`
- Python 3.13.2 with stdlib `sqlite3` at `data/ledgermind.db`.
- LLM client via `openai` SDK pointed at Groq (`https://api.groq.com/openai/v1`), primary `openai/gpt-oss-120b`, fallback `qwen/qwen3-32b`, plus deterministic rule fallback if API key is missing or calls fail.
- Memory client via official `hindsight-client` (`Hindsight(base_url=..., api_key=...)`) wrapped strictly inside `app/memory.py`, with automatic local-memory fallback & UI warning flag if Hindsight Cloud is unconfigured or unreachable.
- Fixed random seed (`42`) in `app/seed.py` for reproducible 25 vendors and 300 invoices across Weeks 1–3.
- Guardrails in `app/agent.py`: require >= 2 consistent memories AND confidence >= 0.8 to auto-handle; novel anomalies flagged `is_suspicious=True` and forced to `ESCALATE`.

## Run Commands
- `pip install -r requirements.txt`
- `copy .env.example .env`
- `python -m app.seed`
- `python scripts/smoke_test.py`
- `uvicorn app.main:app --reload`

## Known Issues
- `hindsight-client` was not pre-installed in the global Python environment; `pip install -r requirements.txt` installs it, and `app/memory.py` includes a graceful local SQLite memory mirror fallback when `HINDSIGHT_API_KEY` or `hindsight-client` is absent.
