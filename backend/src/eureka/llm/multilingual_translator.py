"""Multilingual Indic Translation & Normalization Engine for Project EUREKA.

Calls Google AI Studio via REST API to normalize regional Indic
dialects (Marathi, Varhadi, Ahirani, Konkani, Hindi) into official bilingual Devanagari
Marathi and English for GIGW 3.0 government compliance.
"""

import asyncio
import json
import logging
import os
import re
from typing import Any, Dict, List
import httpx
from dotenv import find_dotenv, load_dotenv

# Load credentials from .env
load_dotenv(find_dotenv(usecwd=True))

logger = logging.getLogger(__name__)

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest")
GEMINI_ENDPOINT = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"

from eureka.core.reference_data import DISTRICTS, DISTRICT_ALIASES

# Canonical 36-district mapping (MH-01 to MH-36) derived from authoritative reference_data
DISTRICT_CODE_MAP: Dict[str, str] = {}
for _code, _div, _name_en, _name_mr, _former in DISTRICTS:
    DISTRICT_CODE_MAP[_name_en.strip().lower()] = _code
    DISTRICT_CODE_MAP[_name_mr.strip()] = _code
    if _former:
        DISTRICT_CODE_MAP[_former.strip().lower()] = _code

for _alias_text, _alias_code, _lang, _kind in DISTRICT_ALIASES:
    DISTRICT_CODE_MAP[_alias_text.strip().lower()] = _alias_code
    DISTRICT_CODE_MAP[_alias_text.strip()] = _alias_code

# Common short Marathi/Devanagari variants aligned to canonical MH-01..MH-36
DISTRICT_CODE_MAP.update({
    "मुंबई": "MH-01",
    "अहमदनगर": "MH-25",
    "संभाजीनगर": "MH-17",
    "औरंगाबाद": "MH-17",
    "उस्मानाबाद": "MH-14",
})

SYS_PROMPT = (
    "You are the Principal Indic Computational Linguist and Normalization Engine for the "
    "Directorate General of Information and Public Relations (DGIPR), Government of Maharashtra (Mantralaya, Mumbai).\n\n"
    "MISSION & GOVERNANCE COMPLIANCE:\n"
    "1. Ingest raw public domain news, civic reports, or social discourse across Maharashtra's 36 districts.\n"
    "2. Accurately detect the regional dialect (Standard Marathi, Varhadi/Vidarbha, Ahirani/Khandesh, "
    "Marathwada, Malvani/Konkani, Dangi, colloquial Hindi, or administrative English).\n"
    "3. Translate and normalize into official Devanagari Marathi and concise bureaucratic English, "
    "adhering strictly to Guidelines for Indian Government Websites (GIGW 3.0) and UX4G accessibility.\n"
    "4. Map to relevant government departments "
    "(Revenue, Public Health, Agriculture, Home/Police, Disaster Management, Urban Development, Water Resources, Food & Civil Supplies).\n\n"
    "OUTPUT FORMAT RULES:\n"
    "- Return strictly a raw, valid JSON object with zero conversational commentary or markdown fencing.\n"
    "- Output schema:\n"
    "{\n"
    '  "marathi_text": "Official, error-free Devanagari Marathi text for government publication",\n'
    '  "english_text": "Crisp, precise, authoritative English translation without conversational filler",\n'
    '  "detected_dialect": "Standard Marathi | Varhadi | Ahirani | Marathwada | Malvani | Konkani | Hindi | English",\n'
    '  "detected_language": "mr | hi | en",\n'
    '  "extracted_department": "Official Department Name or General Administration"\n'
    "}"
)


def _clean_json_response(raw_text: str) -> Dict[str, Any]:
    """Extracts and parses JSON from Gemini model output, stripping markdown fencing."""
    if not raw_text:
        return {}
    raw = raw_text.strip()
    # Strip ```json ... ``` or ``` ... ``` markdown fences
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    if match:
        raw = match.group(1).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception as e:
        logger.warning("JSON parse failed on Gemini response: %s. Raw: %s", e, raw[:200])
    return {}


def _standardize_payload(data: Dict[str, Any], raw_fallback: str) -> Dict[str, Any]:
    """Ensures deterministic schema with both primary and backward-compatible keys."""
    marathi = data.get("marathi_text") or data.get("marathi_translation") or raw_fallback
    english = data.get("english_text") or data.get("english_translation") or raw_fallback
    dialect = data.get("detected_dialect") or data.get("dialect_region") or "Standard Marathi"

    # The model answers with vehicle registration codes, which are other districts here.
    district = None
    lower_text = raw_fallback.lower()
    for name, code in DISTRICT_CODE_MAP.items():
        if name in lower_text:
            district = code
            break

    dept = data.get("extracted_department") or "General Administration Department"
    lang = data.get("detected_language") or ("mr" if any("\u0900" <= ch <= "\u097f" for ch in marathi) else "en")

    return {
        "marathi_text": marathi,
        "english_text": english,
        "detected_dialect": dialect,
        "extracted_district_code": district,
        # Backward compatibility aliases
        "marathi_translation": marathi,
        "english_translation": english,
        "dialect_region": dialect,
        "detected_language": lang,
        "extracted_department": dept,
    }


def _fallback_translation(text: str) -> Dict[str, Any]:
    """Deterministic offline fallback if Gemini API is unreachable or rate limited."""
    clean = (text or "").strip()
    detected_lang = "en"
    if any("\u0900" <= ch <= "\u097f" for ch in clean):
        detected_lang = "mr"

    district_code = None
    lower_text = clean.lower()
    for name, code in DISTRICT_CODE_MAP.items():
        if name in lower_text:
            district_code = code
            break

    marathi = clean if detected_lang == "mr" else "माहिती व जनसंपर्क महासंचालनालय अधिकृत प्रसिद्धी पत्रक"
    english = clean if detected_lang == "en" else "DGIPR Official Press Communication"
    dialect = "Standard Marathi" if detected_lang == "mr" else "English"

    return {
        "marathi_text": marathi,
        "english_text": english,
        "detected_dialect": dialect,
        "extracted_district_code": district_code,
        # Backward compatibility aliases
        "detected_language": detected_lang,
        "dialect_region": dialect,
        "marathi_translation": marathi,
        "english_translation": english,
        "extracted_department": "General Administration Department",
    }


def _api_keys() -> List[str]:
    """The main key, then the comma-separated fallback keys."""
    names = (os.environ.get("GOOGLE_STUDIO_API_KEY"), os.environ.get("GOOGLE_STUDIO_FALLBACK_API_KEYS"))
    return [key.strip() for key in ",".join(filter(None, names)).split(",") if key.strip()]


def translate_and_normalize_indic(text: str, source_hint: str = "auto") -> Dict[str, Any]:
    """Synchronous translation and Indic normalization via Google AI Studio.

    Each key is tried in turn until one is accepted. A timeout ends the attempt, so a slow model
    cannot hold a worker once per key.

    Returns strict JSON:
    {"marathi_text": "...", "english_text": "...", "detected_dialect": "...", "extracted_district_code": "MH-XX"}
    """
    clean_text = (text or "").strip()
    if not clean_text:
        return _fallback_translation("")

    keys = _api_keys()
    if not keys:
        logger.warning("GOOGLE_STUDIO_API_KEY not configured, using deterministic fallback.")
        return _fallback_translation(clean_text)

    payload = {
        "contents": [{"parts": [{"text": f"{SYS_PROMPT}\n\nText to analyze:\n{clean_text[:4000]}"}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }

    try:
        with httpx.Client(timeout=15.0) as client:
            for number, key in enumerate(keys, 1):
                resp = client.post(GEMINI_ENDPOINT, headers={"X-goog-api-key": key}, json=payload)
                if resp.status_code != 200:
                    logger.warning("Gemini API error %s with key %d of %d", resp.status_code, number, len(keys))
                    continue
                candidates = resp.json().get("candidates") or [{}]
                parts = candidates[0].get("content", {}).get("parts") or [{}]
                parsed = _clean_json_response(parts[0].get("text", ""))
                if parsed:
                    return _standardize_payload(parsed, clean_text)
                break
    except Exception as exc:
        logger.warning("Failed to invoke %s: %s", GEMINI_MODEL, type(exc).__name__)

    return _fallback_translation(clean_text)


async def translate_and_normalize_indic_async(text: str, source_hint: str = "auto") -> Dict[str, Any]:
    """Asynchronous translation and Indic normalization via Google AI Studio."""
    return await asyncio.to_thread(translate_and_normalize_indic, text, source_hint)
