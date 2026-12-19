"""Groq LLM client wrapper (OpenAI-compatible) with retries, JSON fallback, and deterministic safety net."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from dotenv import load_dotenv

load_dotenv()

GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip()
PRIMARY_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "qwen/qwen3-32b").strip()
VALID_DECISIONS = {"AUTO_RESOLVE", "ESCALATE", "REJECT", "HOLD"}

_LAST_LLM_STATUS: dict[str, Any] = {"mode": "uninitialized", "model": PRIMARY_MODEL, "warning": None}


def get_llm_status() -> dict[str, Any]:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    configured = bool(api_key and not api_key.startswith("your_"))
    return {
        "groq_configured": configured,
        "primary_model": PRIMARY_MODEL,
        "fallback_model": FALLBACK_MODEL,
        "mode": _LAST_LLM_STATUS["mode"] if _LAST_LLM_STATUS["mode"] != "uninitialized" else ("groq" if configured else "deterministic_fallback"),
        "warning": _LAST_LLM_STATUS["warning"] or (None if configured else "GROQ_API_KEY not configured; using deterministic decision fallback."),
    }


def _extract_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except Exception:
            return None
    return None


def _normalize_payload(data: dict[str, Any]) -> dict[str, Any] | None:
    decision = str(data.get("decision", "")).upper().strip()
    if decision not in VALID_DECISIONS:
        return None
    try:
        confidence = float(data.get("confidence", 0.5))
    except Exception:
        confidence = 0.5
    confidence = max(0.0, min(1.0, round(confidence, 2)))
    reasoning = str(data.get("reasoning", "")).strip() or "Decision based on 3-way match and recalled history."
    used_ids = data.get("memory_ids") or []
    if not isinstance(used_ids, list):
        used_ids = [str(used_ids)]
    return {
        "decision": decision,
        "confidence": confidence,
        "is_suspicious": bool(data.get("is_suspicious", False)),
        "reasoning": reasoning,
        "memory_ids": [str(x) for x in used_ids],
    }


def decide_exception_with_llm(
    exception_dict: dict[str, Any],
    memories: list[dict[str, Any]],
    vendor_insight: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """Call Groq LLM (3 retries + fallback model + simpler prompt) and return (parsed_decision, source_model)."""
    global _LAST_LLM_STATUS
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key or api_key.startswith("your_"):
        _LAST_LLM_STATUS = {
            "mode": "deterministic_fallback",
            "model": "deterministic",
            "warning": "GROQ_API_KEY not configured; using deterministic fallback.",
        }
        return None, "deterministic_fallback"

    try:
        from openai import OpenAI  # type: ignore
    except Exception as exc:
        _LAST_LLM_STATUS = {
            "mode": "deterministic_fallback",
            "model": "deterministic",
            "warning": f"openai package unavailable ({exc}); using deterministic fallback.",
        }
        return None, "deterministic_fallback"

    client = OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, timeout=20.0)

    mem_lines = [
        f"- [{m['id']}] ({m.get('exception_type')}, delta={m.get('delta_pct')}%, "
        f"resolution={m.get('resolution')}, approver={m.get('approver')}): {m['text']}"
        for m in memories
    ]
    mem_block = "\n".join(mem_lines) if mem_lines else "NONE (0 recalled memories)."

    system_prompt = (
        "You are LedgerMind, an Accounts Payable Exceptions Agent. "
        "Decide ONE action from: AUTO_RESOLVE, ESCALATE, REJECT, HOLD.\n"
        "Strict policy:\n"
        "1. If there are fewer than 2 consistent past human resolutions for this exact exception type, you MUST choose ESCALATE.\n"
        "2. Only choose AUTO_RESOLVE, REJECT, or HOLD with confidence >= 0.8 when >= 2 consistent memories support that exact resolution.\n"
        "3. If the current exception magnitude, amount, or direction strongly deviates from the vendor's remembered pattern "
        "(e.g. 16.5% freight surcharge when past memories show 2-4%, or INR 680,000 missing-PO when past retainers are <250,000, "
        "or overbilling > GRN when past partials matched GRN), set is_suspicious=true and choose ESCALATE.\n"
        "Return ONLY valid JSON with keys: decision, confidence (0..1), is_suspicious (bool), reasoning (1-2 sentences), memory_ids (list of IDs relied on)."
    )

    user_prompt = (
        f"Vendor: {exception_dict.get('vendor_name')} ({exception_dict.get('vendor_id')})\n"
        f"Invoice: {exception_dict.get('invoice_number')} (INR {exception_dict.get('invoice_amount')})\n"
        f"Exception Type: {exception_dict.get('exception_type')}\n"
        f"Summary: {exception_dict.get('summary')}\n"
        f"Delta: INR {exception_dict.get('delta_amount')} ({exception_dict.get('delta_pct')}%)\n"
        f"Evidence: {json.dumps(exception_dict.get('evidence', {}))}\n"
        f"Vendor Reflection Insight: {vendor_insight or 'None yet'}\n"
        f"Recalled Memories:\n{mem_block}"
    )

    models_to_try = [PRIMARY_MODEL, PRIMARY_MODEL, FALLBACK_MODEL]
    for attempt, model_name in enumerate(models_to_try):
        try:
            prompt_text = user_prompt if attempt < 2 else (
                f"Exception: {exception_dict.get('exception_type')} for {exception_dict.get('vendor_name')}, "
                f"delta {exception_dict.get('delta_pct')}%. Memories count={len(memories)}. "
                f"Respond ONLY with JSON: {{\"decision\":\"ESCALATE\",\"confidence\":0.5,\"is_suspicious\":false,\"reasoning\":\"...\",\"memory_ids\":[]}}"
            )
            kwargs: dict[str, Any] = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt_text},
                ],
                "temperature": 0.1,
                "max_tokens": 350,
            }
            if attempt == 0:
                kwargs["response_format"] = {"type": "json_object"}

            resp = client.chat.completions.create(**kwargs)
            raw = resp.choices[0].message.content or ""
            parsed = _extract_json(raw)
            if parsed:
                norm = _normalize_payload(parsed)
                if norm is not None:
                    _LAST_LLM_STATUS = {"mode": "groq", "model": model_name, "warning": None}
                    return norm, model_name
        except Exception as exc:
            _LAST_LLM_STATUS = {
                "mode": "groq_retry",
                "model": model_name,
                "warning": f"Groq attempt {attempt + 1} failed ({exc}); falling back.",
            }
        time.sleep(0.4 * (attempt + 1))

    _LAST_LLM_STATUS = {
        "mode": "deterministic_fallback",
        "model": "deterministic",
        "warning": "Groq LLM failed after 3 tries; used deterministic policy fallback.",
    }
    return None, "deterministic_fallback"
