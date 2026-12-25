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
from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional, Tuple, Union

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from eureka.copilot.config import get_copilot_settings
from eureka.copilot.evidence import EvidenceItem, EvidencePack
from eureka.copilot.policy_guardrail import _MH_CODE_RE, _extract_district_mentions
from eureka.copilot.verifier import normalize_numerals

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


_NOT_IN_WORD = r"(?<![\w\u0900-\u097F])"
_WORD_END = r"(?![\w\u0900-\u097F])"

_MONTHS = {
    name: month
    for month, names in enumerate(
        (
            "january jan जानेवारी जनवरी",
            "february feb फेब्रुवारी फरवरी",
            "march mar मार्च",
            "april apr एप्रिल अप्रैल",
            "may मे मई",
            "june jun जून",
            "july jul जुलै जुलाई",
            "august aug ऑगस्ट अगस्त",
            "september sept sep सप्टेंबर सितंबर",
            "october oct ऑक्टोबर अक्टूबर",
            "november nov नोव्हेंबर नवंबर",
            "december dec डिसेंबर दिसंबर",
        ),
        start=1,
    )
    for name in names.split()
}
_MONTH = rf"{_NOT_IN_WORD}(?P<month>{'|'.join(sorted(_MONTHS, key=len, reverse=True))}){_WORD_END}\.?"
_DATE_RES = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(?<!\d)(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})(?!\d)",
        r"(?<!\d)(?P<day>\d{1,2})[/.-](?P<month>\d{1,2})[/.-](?P<year>\d{4})(?!\d)",
        rf"(?<!\d)(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH}(?:,?\s+(?P<year>\d{{4}})(?!\d))?",
        rf"{_MONTH}\s+(?P<day>\d{{1,2}})(?!\d)(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{{4}})(?!\d))?",
    )
]

# "one" and "एक" are usually pronouns or articles, so only "one <countable>" is a quantity.
_NUMBER_WORDS = {
    word: value
    for value, words in {
        0: "zero शून्य",
        2: "two दोन दो",
        3: "three तीन",
        4: "four चार",
        5: "five पाच पांच पाँच",
        6: "six सहा छह",
        7: "seven सात",
        8: "eight आठ",
        9: "nine नऊ नौ",
        10: "ten दहा दस",
        11: "eleven अकरा ग्यारह",
        12: "twelve बारा बारह",
        15: "fifteen पंधरा पंद्रह",
        20: "twenty वीस बीस",
        30: "thirty तीस",
        40: "forty चाळीस चालीस",
        50: "fifty पन्नास पचास",
        60: "sixty साठ",
        70: "seventy सत्तर",
        80: "eighty ऐंशी अस्सी",
        90: "ninety नव्वद नब्बे",
        100: "hundred शंभर सौ",
        1000: "thousand हजार हज़ार",
        100_000: "lakh लाख",
        1_000_000: "million",
        10_000_000: "crore कोटी करोड़",
    }.items()
    for word in words.split()
}
_NUMBER_WORDS["one"] = 1
_COUNTABLE = r"\s+(?:(?:open|active|new|pending)\s+)?(?:tickets?|alerts?|rumou?rs?|complaints?|grievances?|events?|cases?|incidents?)\b"
_NUMBER_RE = re.compile(
    r"(?<!\w)(?:(?P<identifier>[^\W\d_][\w-]*\d[\w-]*)"
    r"|(?P<sign>[-−])?(?P<digits>\d+(?:\.\d+)?)(?P<unit>[^\W\d_]*))"
    rf"|{_NOT_IN_WORD}(?P<word>one(?={_COUNTABLE})|"
    rf"{'|'.join(sorted(_NUMBER_WORDS.keys() - {'one'}, key=len, reverse=True))}){_WORD_END}",
    re.IGNORECASE,
)

_APPROXIMATE_RE = re.compile(
    r"(?:about|around|nearly|almost|approximately|roughly|सुमारे|जवळपास|अंदाजे|लगभग|करीब|~)\s*$", re.IGNORECASE
)
_DECREASE = (
    r"(?:fell|fall(?:en|ing)?|drop(?:ped|ping)?|declin(?:e|ed|ing)|decreas(?:e|ed|ing)|down|lost|"
    r"reduc(?:ed|tion)|minus|घट\S*|घस\S*|कमी|गिर\S*|कम|नकारात्मक|उणे)"
)
_DECREASE_BEFORE_RE = re.compile(rf"{_NOT_IN_WORD}{_DECREASE}(?:\s+(?:\S+\s+){{0,3}}?(?:by|of))?\s*$", re.IGNORECASE)
_DECREASE_AFTER_RE = re.compile(r"\s*(?:\S+\s+){0,2}(?:घट|घस|कमी|गिर|कम(?:\s|$))")

_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+(?!\[\s*E\d)|\n+", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"[,;]\s+|\s(?:and|while|whereas|but|आणि|तर|और|जबकि)\s", re.IGNORECASE)
_CHIP_RE = re.compile(r"\[\s*E\d+(?:[\s,;]+E\d+)*\s*\]", re.IGNORECASE)


class _Quantity(NamedTuple):
    value: Union[float, str]  # dates and identifiers such as TKT-101 stay text
    tolerance: float
    unit: str
    before: str
    after: str


def _inline_ids(text: str) -> List[str]:
    return re.findall(r"\bE\d+\b", " ".join(_CHIP_RE.findall(text)).upper())


def _quantities(text: str) -> List[_Quantity]:
    """Read every date, number, number word and numbered identifier in the text."""
    text = _MH_CODE_RE.sub("", _CHIP_RE.sub("", normalize_numerals(text)))
    found: List[_Quantity] = []

    def _take_date(match: "re.Match[str]") -> str:
        month = match["month"].lower()
        year = match["year"] or "????"
        found.append(_Quantity(f"{year}-{int(_MONTHS.get(month, month)):02d}-{int(match['day']):02d}", 0, "", "", ""))
        return " "

    for date_re in _DATE_RES:
        text = date_re.sub(_take_date, text)

    for match in _NUMBER_RE.finditer(text):
        before, after = text[: match.start()], text[match.end() :]
        if match["identifier"]:
            found.append(_Quantity(match["identifier"].lower(), 0, "", before, after))
            continue
        if match["word"]:
            value, decimals = float(_NUMBER_WORDS[match["word"].lower()]), 0
        else:
            value, decimals = float(match["digits"]), len(match["digits"].partition(".")[2])
        if match["sign"] or _DECREASE_BEFORE_RE.search(before) or _DECREASE_AFTER_RE.match(after):
            value = -value
        rounded = decimals or _APPROXIMATE_RE.search(before)
        tolerance = (0.5 * 10**-decimals if rounded else 0) + 1e-9
        found.append(_Quantity(value, tolerance, match["unit"] or "", before, after))
    return found


def _by_district(text: str, districts: FrozenSet[str] = frozenset()) -> List[Tuple[str, FrozenSet[str], str]]:
    """Split text into (sentence, districts, clause); unnamed parts inherit the last district."""
    parts = []
    for sentence in _SENTENCE_RE.split(text):
        clauses = _CLAUSE_RE.split(sentence)
        named = [frozenset(_extract_district_mentions(clause)) for clause in clauses]
        # Clauses pair numbers with districts only when each names one district and a number.
        if len(set(filter(None, named))) > 1 and named[0] and all(
            len(names) == 1 and _quantities(clause) for names, clause in zip(named, clauses) if names
        ):
            for names, clause in zip(named, clauses):
                districts = names or districts
                parts.append((sentence, districts, clause))
        else:
            districts = frozenset().union(*named) or districts
            parts.append((sentence, districts, sentence))
    return parts


def _supports(claimed: _Quantity, shown: _Quantity) -> bool:
    if isinstance(claimed.value, str) or isinstance(shown.value, str):
        if claimed.value == shown.value:
            return True
        return str(claimed.value).startswith("????") and str(claimed.value)[4:] == str(shown.value)[4:]
    if shown.unit and not (claimed.unit or claimed.after.lstrip(" -")).lower().startswith(shown.unit[0].lower()):
        return False
    return abs(claimed.value - shown.value) <= claimed.tolerance


def _named_metrics(claimed: _Quantity, items: List[EvidenceItem]) -> List[EvidenceItem]:
    """Items whose metric label sits directly beside the number, or all items when none does."""
    beside = []
    for item in items:
        label = re.escape((item.metric or "").replace("_", " "))
        if label and (
            re.search(rf"\b{label}(?:\s+(?:is|was|of|at))?[\s:=#]*$", claimed.before, re.IGNORECASE)
            or re.match(rf"\s+{label}\b", claimed.after, re.IGNORECASE)
        ):
            beside.append(item)
    return beside or items


def bind_numbers(answer: str, cited_ids: List[str], evidence_pack: EvidencePack) -> List[Dict[str, Any]]:
    """Match each quantity in the answer to a cited item for the same district.

    Only the entity, metric and value count, because the prompt shows the model nothing
    else from an item. Unsupported quantities get ``evidence: None``.
    """
    cited = [item for item in evidence_pack.items if item.id in cited_ids]
    shown: Dict[str, List[Tuple[FrozenSet[str], List[_Quantity]]]] = {}
    for item in cited:
        home = frozenset(_extract_district_mentions(item.entity) or _extract_district_mentions(item.source_id))
        label = f"{item.entity} {(item.metric or '').replace('_', ' ')}"
        shown[item.id] = [(home, _quantities(label))] + [
            (districts, _quantities(clause)) for _, districts, clause in _by_district(str(item.value), home)
        ]

    bound = []
    for sentence, districts, clause in _by_district(answer):
        inline = _inline_ids(sentence)
        items = [item for item in cited if not inline or item.id in inline]
        for claimed in _quantities(clause):
            evidence_id = next(
                (
                    item.id
                    for item in _named_metrics(claimed, items)
                    for owners, quantities in shown[item.id]
                    if (not districts or not owners or owners & districts)
                    and any(_supports(claimed, quantity) for quantity in quantities)
                ),
                None,
            )
            bound.append({"value": claimed.value, "evidence": evidence_id})
    return bound


def _ungrounded_numbers(answer: str, cited_ids: List[str], evidence_pack: EvidencePack) -> List[Any]:
    """Return the quantities in the answer that no cited evidence item supports."""
    return [n["value"] for n in bind_numbers(answer, cited_ids, evidence_pack) if n["evidence"] is None]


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
