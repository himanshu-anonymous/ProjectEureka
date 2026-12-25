"""Sovereign Local LLM Client (OpenAI-Compatible /chat/completions) for Nirdeshak v3.

Calls `{COPILOT_LOCAL_LLM_URL}/chat/completions` as primary synthesis backend when
configured, validates output strictly into Pydantic `NirdeshakBrief`, and allows the
router to fall back cleanly to deterministic grounded synthesis if `eureka_llm` fails
or times out.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, List, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from eureka.copilot.config import get_copilot_settings
from eureka.copilot.evidence import EvidencePack
from eureka.copilot.policy_guardrail import _extract_numeric_claims_from_text

logger = logging.getLogger("eureka.copilot.local_llm_client")


class NirdeshakBrief(BaseModel):
    """Strictly validated structured synthesis output from sovereign local LLM."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(default="")
    cited_ids: List[str] = Field(default_factory=list)
    abstained: bool = False

    @model_validator(mode="after")
    def _validate_brief(self) -> "NirdeshakBrief":
        self.answer = (self.answer or "").strip()
        cleaned_ids: List[str] = []
        for cid in self.cited_ids:
            norm = re.sub(r"[\[\]\s]+", "", str(cid or "")).upper()
            if norm and norm not in cleaned_ids:
                cleaned_ids.append(norm)
        self.cited_ids = cleaned_ids
        if not self.abstained and not self.answer:
            raise ValueError("Non-abstained NirdeshakBrief must provide a non-empty answer.")
        return self


def _extract_json_payload(raw_text: str) -> Any:
    """Parse raw model content (with optional fenced JSON block) into Python dict."""
    cleaned = re.sub(r"```(?:json)?", "", raw_text or "", flags=re.IGNORECASE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def _ungrounded_numbers(answer: str, cited_ids: List[str], evidence_pack: EvidencePack) -> List[float]:
    """Return numbers in the answer that no cited evidence item supports at display rounding."""
    cited = [
        [it.entity, it.value, it.raw_data] for it in evidence_pack.items if it.id in cited_ids
    ]
    evidence_text = json.dumps(cited, default=str, ensure_ascii=False)
    # Compare magnitudes: "fell by 5" is a valid reading of -5.
    allowed = [abs(n) for n in _extract_numeric_claims_from_text(evidence_text)]

    ungrounded = []
    for number in _extract_numeric_claims_from_text(answer):
        decimals = 0 if number.is_integer() else len(str(number).split(".")[-1])
        tolerance = 0.5 * 10**-decimals + 1e-9
        if not any(abs(abs(number) - value) <= tolerance for value in allowed):
            ungrounded.append(number)
    return ungrounded


class LocalLLMClient:
    """Async OpenAI-compatible client for sovereign local `eureka_llm` synthesis."""

    def __init__(self, *, timeout_seconds: Optional[float] = None) -> None:
        self._timeout_override = timeout_seconds

    def is_configured(self) -> bool:
        settings = get_copilot_settings()
        return bool((settings.COPILOT_LOCAL_LLM_URL or "").strip())

    async def synthesize_brief(
        self,
        *,
        query: str,
        evidence_pack: EvidencePack,
        language: str = "en",
        preferences: Optional[List[str]] = None,
    ) -> Optional[NirdeshakBrief]:
        """Synthesize a strictly validated `NirdeshakBrief` from `evidence_pack`.

        Returns `None` when `COPILOT_LOCAL_LLM_URL` is unconfigured or when the local
        LLM fails, times out, returns invalid JSON/schema, or fails citation validation,
        so callers fall back cleanly to deterministic grounded synthesis.
        """
        settings = get_copilot_settings()
        base_url = (settings.COPILOT_LOCAL_LLM_URL or "").strip()
        if not base_url or settings.COPILOT_KILL_SWITCH:
            return None

        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        model_name = (settings.COPILOT_LOCAL_LLM_MODEL or "nirdeshak-local").strip()
        timeout_s = float(
            self._timeout_override
            if self._timeout_override is not None
            else min(float(getattr(settings, "COPILOT_TIMEOUT_SECONDS", 10.0) or 10.0), 20.0)
        )

        pref_block = (
            f"Officer presentation preferences: {'; '.join(preferences)}\n"
            if preferences
            else ""
        )
        system_msg = (
            "You are Nirdeshak, the governed DGIPR Maharashtra intelligence assistant. "
            "Use ONLY the verified EvidencePack provided. Never invent district codes, "
            "numbers, or facts. Return ONLY valid JSON matching schema: "
            '{"answer": "<grounded brief with [E#] citations>", "cited_ids": ["E1"], "abstained": false}. '
            "If the EvidencePack does not answer the query, set abstained=true and cited_ids=[]."
        )
        user_msg = (
            f"Language: {language.upper()}\n"
            f"{pref_block}"
            f"Officer Query: {query}\n\n"
            f"Verified EvidencePack:\n{evidence_pack.format_for_prompt()}\n\n"
            "Output ONLY the JSON object."
        )

        payload = {
            "model": model_name,
            "temperature": 0.0,
            "max_tokens": min(1024, int(settings.COPILOT_MAX_OUTPUT_TOKENS)),
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ],
        }

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s)) as client:
                resp = await client.post(
                    endpoint,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
            if resp.status_code != 200:
                logger.warning(
                    "Local LLM returned HTTP %d from %s",
                    resp.status_code,
                    endpoint,
                )
                return None

            body = resp.json()
            choices = body.get("choices") or []
            if not choices or not isinstance(choices, list):
                logger.warning("Local LLM response missing choices array.")
                return None
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str) or not content.strip():
                logger.warning("Local LLM response had empty message content.")
                return None

            parsed = _extract_json_payload(content)
            brief = NirdeshakBrief.model_validate(parsed)

            valid_ids = {it.id.upper(): it.id for it in evidence_pack.items}
            brief.cited_ids = [valid_ids[cid] for cid in brief.cited_ids if cid in valid_ids]
            if not brief.abstained and evidence_pack.items and not brief.cited_ids:
                logger.warning(
                    "Local LLM NirdeshakBrief lacked any valid EvidencePack citations; falling back."
                )
                return None
            if not brief.abstained:
                ungrounded = _ungrounded_numbers(brief.answer, brief.cited_ids, evidence_pack)
                if ungrounded:
                    logger.warning(
                        "Local LLM brief had %d number(s) absent from cited evidence; falling back.",
                        len(ungrounded),
                    )
                    return None
            return brief
        except Exception as exc:
            logger.warning("Local LLM synthesis failed (%s); using deterministic fallback.", exc)
            return None
