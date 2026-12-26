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
import unicodedata
from typing import Any, Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Set, Tuple, Union

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from eureka.copilot.config import get_copilot_settings
from eureka.copilot.evidence import EvidenceItem, EvidencePack
from eureka.copilot.policy_guardrail import _MH_CODE_RE, _extract_district_mentions
from eureka.copilot.verifier import normalize_numerals

logger = logging.getLogger("eureka.copilot.local_llm_client")

# The CPU model reads about 115 tokens a second and writes about 14, so both ends are kept short.
MAX_PROMPT_ITEMS = 16
MAX_BRIEF_TOKENS = 400
_BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "cited_ids": {"type": "array", "items": {"type": "string"}},
        "abstained": {"type": "boolean"},
    },
    "required": ["answer", "cited_ids", "abstained"],
    "additionalProperties": False,
}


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
        1.5: "दीड डेढ़",
        2.5: "अडीच ढाई",
        12: "twelve dozen बारा बारह डझन दर्जन",
        13: "thirteen तेरा तेरह",
        14: "fourteen चौदा चौदह",
        15: "fifteen पंधरा पंद्रह",
        16: "sixteen सोळा सोलह",
        17: "seventeen सतरा सत्रह",
        18: "eighteen अठरा अठारह",
        19: "nineteen एकोणीस उन्नीस",
        20: "twenty वीस बीस",
        25: "पंचवीस पच्चीस",
        30: "thirty तीस",
        40: "forty चाळीस चालीस",
        50: "fifty पन्नास पचास",
        60: "sixty साठ",
        70: "seventy सत्तर",
        80: "eighty ऐंशी अस्सी",
        90: "ninety नव्वद नब्बे",
        100: "hundred शंभर सौ",
        1000: "thousand हजार हज़ार",
        100_000: "lakh lakhs लाख",
        1_000_000: "million",
        10_000_000: "crore crores कोटी करोड़",
        1_000_000_000: "billion अब्ज अरब",
    }.items()
    for word in unicodedata.normalize("NFC", words).split()
}
_SCALES = {word: value for word, value in _NUMBER_WORDS.items() if value >= 100}
_SCALES.update({"k": 1000, "cr": 10_000_000, "लाखां": 100_000, "हजारां": 1000, "हज़ारों": 1000, "कोटीं": 10_000_000})
_NUMBER_WORDS.update({"दोनशे": 200, "तीनशे": 300, "चारशे": 400, "पाचशे": 500})
_NUMBER_WORDS["one"] = 1
_NUMBER_WORDS.update({"no": 0, "एकही": 0})
# एकवीस, twenty-seven, dozens or doubled have no value here, so only evidence using the same word supports them.
_COMPOUND_NUMBER = (
    r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[- ](?:one|two|three|four|five|six|seven|eight|nine)"
    r"|[\u0900-\u097F]+(?:वीस|तीस|चाळीस|तालीस|वन्न|पन्नास|सष्ट|हत्तर|ऐंशी|ण्णव|क्कीस|ब्बीस|ाईस|ेईस|ौबीस|सठ)"
    r"|dozens|hundreds|thousands|doubled|tripled|halved|शेकडो|हजारो|सैकड़ों|दुप्पट|तिप्पट|दोगुन[\u0900-\u097F]*"
)
_COUNTABLE = r"\s+(?:(?:open|active|new|pending)\s+)?(?:tickets?|alerts?|rumou?rs?|complaints?|grievances?|events?|cases?|incidents?)\b"
_UNITS = {
    word: unit
    for unit, words in {
        "%": r"% percent per\s?cent टक्क[\u0900-\u097F]* प्रतिशत फीसदी",
        "km": r"km kms kilomet(?:re|er)s? किमी कि\.मी\. किलोमीटर",
        "day": r"days? दिवस[\u0900-\u097F]* दिन",
        "hour": r"h hrs? hours? तास घंटे",
        "week": r"weeks? आठवड[\u0900-\u097F]* हफ्त[\u0900-\u097F]*",
        "month": r"months? महिन[\u0900-\u097F]* महीन[\u0900-\u097F]*",
        "year": r"years? वर्ष[\u0900-\u097F]* साल",
        "times": r"x times fold पट[\u0900-\u097F]* गुना",
        "rupee": r"rupees? रुपय[\u0900-\u097F]* रुपये",
        "people": r"people persons? deaths? जण[\u0900-\u097F]* लोक[\u0900-\u097F]* लोग[\u0900-\u097F]* मृत्यू मौतें",
    }.items()
    for word in words.split()
}
_UNIT_RE = re.compile(
    "|".join(rf"(?P<u{i}>{word}(?![\w\u0900-\u097F]))" for i, word in enumerate(_UNITS)), re.IGNORECASE
)
_UNIT_NAMES = list(_UNITS.values())


def _any_word(words: Iterable[str]) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


_NUMBER_RE = re.compile(
    r"(?<!\w)(?:(?P<identifier>[^\W\d_][\w-]*\d[\w-]*)|(?P<sign>[-−])?(?P<digits>\d+(?:\.\d+)?))"
    rf"(?:\s*(?P<scale>{_any_word(_SCALES)})(?:हून|पेक्षा|वर|च[\u0900-\u097F]*)?{_WORD_END})?"
    rf"|{_NOT_IN_WORD}(?P<compound>{_COMPOUND_NUMBER}){_WORD_END}"
    rf"|{_NOT_IN_WORD}(?P<word>(?:one|no)(?={_COUNTABLE})|{_any_word(_NUMBER_WORDS.keys() - {'one', 'no'})}){_WORD_END}"
    rf"(?:\s+(?P<word_scale>{_any_word(_SCALES)}){_WORD_END})?",
    re.IGNORECASE,
)
_OUT_OF_HUNDRED_RE = re.compile(rf"(?<=\d)\s*(?:/|out of)\s*100(?!\.?\d)(?!{_COUNTABLE})", re.IGNORECASE)

_APPROXIMATE_RE = re.compile(
    r"(?:about|around|nearly|almost|approximately|roughly|सुमारे|जवळपास|अंदाजे|लगभग|करीब|~)\s*$", re.IGNORECASE
)
_DECREASE = (
    r"(?:fell|fall(?:en|ing)?|drop(?:ped|ping)?|declin(?:e|ed|ing)|decreas(?:e|ed|ing)|down|lost|"
    r"reduc(?:ed|tion)|minus|घट(?!न)\S*|घस\S*|कमी|गिर\S*|कम|नकारात्मक|उणे)"
)
_DECREASE_BEFORE_RE = re.compile(rf"{_NOT_IN_WORD}{_DECREASE}(?:\s+(?:\S+\s+){{0,3}}?(?:by|of))?\s*$", re.IGNORECASE)
_DECREASE_AFTER_RE = re.compile(r"\s*(?:\S+\s+){0,2}(?:घट(?!न)|घस|कमी|गिर|कम(?:\s|$))")

_SENTENCE_RE = re.compile(r"(?<=[.!?।])\s+(?!\[\s*E\d)|\n+", re.IGNORECASE)
_AT_LEAST_RE = re.compile(r"(?:कम से कम|कमीत कमी)\s*$")
_RESPECTIVE_RE = re.compile(r"respectively|अनुक्रमे|क्रमशः|\d\S*\s*(?:,|and|आणि|और|व)\s*\d", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"[,;]\s+|\s(?:and|while|whereas|but|आणि|तर|और|जबकि)\s", re.IGNORECASE)
_CHIP_RE = re.compile(r"\[\s*E\d+(?:[\s,;]+E\d+)*\s*\]", re.IGNORECASE)


class _Quantity(NamedTuple):
    value: Union[float, str]  # identifiers such as TKT-101 and dates stay text
    tolerance: float = 0
    unit: str = ""
    before: str = ""
    after: str = ""
    is_date: bool = False


def _inline_ids(text: str) -> List[str]:
    return re.findall(r"\bE\d+\b", " ".join(_CHIP_RE.findall(text)).upper())


def _unit(text: str) -> str:
    match = _UNIT_RE.match(text.lstrip(" -"))
    return _UNIT_NAMES[int(match.lastgroup[1:])] if match and match.lastgroup else ""


def _take_dates(text: str) -> Tuple[str, List[_Quantity]]:
    """Return the text without citation chips and dates, and the dates it held."""
    text = _CHIP_RE.sub("", unicodedata.normalize("NFC", normalize_numerals(text)))
    dates: List[_Quantity] = []

    def _take_date(match: "re.Match[str]") -> str:
        month = match["month"].lower()
        year = match["year"] or "????"
        dates.append(
            _Quantity(f"{year}-{int(_MONTHS.get(month, month)):02d}-{int(match['day']):02d}", is_date=True)
        )
        return " "

    for date_re in _DATE_RES:
        text = date_re.sub(_take_date, text)
    return _OUT_OF_HUNDRED_RE.sub("", text), dates


def _quantities(text: str) -> List[_Quantity]:
    """Read every date, number, number word and numbered identifier in the text."""
    text, found = _take_dates(text)
    for match in _NUMBER_RE.finditer(text):
        before, after = text[: match.start()], text[match.end() :]
        if match["identifier"]:
            if not _MH_CODE_RE.fullmatch(match["identifier"]):
                found.append(_Quantity(match["identifier"].lower(), before=before, after=after))
            continue
        if match["compound"] and match["compound"].lower() not in _NUMBER_WORDS:
            found.append(_Quantity(match["compound"].lower(), before=before, after=after))
            continue
        if match["word"] or match["compound"]:
            value, decimals = float(_NUMBER_WORDS[(match["word"] or match["compound"]).lower()]), 0
        else:
            value, decimals = float(match["digits"]), len(match["digits"].partition(".")[2])
        scale = _SCALES.get((match["scale"] or match["word_scale"] or "").lower(), 1)
        decreased = _DECREASE_BEFORE_RE.search(before) and not _AT_LEAST_RE.search(before)
        if match["sign"] or decreased or _DECREASE_AFTER_RE.match(after):
            value = -value
        rounded = decimals or _APPROXIMATE_RE.search(before)
        tolerance = (0.5 * 10**-decimals if rounded else 0) + 1e-9
        unit = "rupee" if re.search(r"(?:₹|\brs\.?)\s*$", before, re.IGNORECASE) else _unit(after)
        found.append(_Quantity(value * scale, tolerance * scale, unit, before, after))
    return found


_Part = Tuple[str, FrozenSet[str], List[_Quantity]]


def _pair_by_order(sentence: str, quantities: List[_Quantity]) -> Optional[List[str]]:
    """Give each number its own district when the wording makes the order unambiguous."""
    order, codes, start = "", [], 0
    text, _ = _take_dates(sentence)
    for quantity in [*quantities, None]:
        end = len(text) - len(quantity.after) if quantity else len(text)
        for fragment in re.split(rf"{_CLAUSE_RE.pattern}|[()/:]", text[start:end], flags=re.IGNORECASE):
            named = _extract_district_mentions(fragment)
            if len(named) > 1:
                return None
            if named and not named <= set(codes):
                codes.extend(named)
                order += "D"
        if quantity is not None:
            order += "Q"
        start = end
    count = len(codes)
    listed = order == "D" * count + "Q" * count and _RESPECTIVE_RE.search(text)
    return codes if order in ("DQ" * count, "QD" * count) or listed else None


def _by_district(text: str, districts: FrozenSet[str] = frozenset()) -> List[_Part]:
    """Split text into (sentence, districts, quantities); unnamed parts inherit the last district."""
    parts: List[_Part] = []
    for sentence in _SENTENCE_RE.split(text):
        named = frozenset(_extract_district_mentions(sentence))
        quantities = _quantities(sentence)
        numbers = [quantity for quantity in quantities if not quantity.is_date]
        districts = named or districts
        if len(named) < 2 or not numbers:
            parts.append((sentence, districts, quantities))
            continue

        parts.append((sentence, named, [quantity for quantity in quantities if quantity.is_date]))
        clauses = _CLAUSE_RE.split(sentence)
        owners = [frozenset(_extract_district_mentions(clause)) for clause in clauses]
        clause_numbers = [[q for q in _quantities(clause) if not q.is_date] for clause in clauses]
        if owners[0] and all(len(names) == 1 and found for names, found in zip(owners, clause_numbers) if names):
            owner = owners[0]
            for names, found in zip(owners, clause_numbers):
                owner = names or owner
                parts.append((sentence, owner, found))
            continue
        codes = _pair_by_order(sentence, numbers)
        if codes:
            parts.extend((sentence, frozenset({code}), [number]) for code, number in zip(codes, numbers))
        else:
            parts.append((sentence, named, numbers))
    return parts


def _supports(claimed: _Quantity, shown: _Quantity, metric_unit: Optional[str]) -> bool:
    """Compare one claimed quantity with one shown; metric_unit is set only for bare numeric values."""
    if isinstance(claimed.value, str) or isinstance(shown.value, str):
        if claimed.value == shown.value:
            return True
        return str(claimed.value).startswith("????") and str(claimed.value)[4:] == str(shown.value)[4:]
    difference = abs(claimed.value - shown.value)
    if metric_unit is not None:
        if claimed.unit == "%" and metric_unit != "%" and abs(shown.value) <= 1:
            difference = abs(claimed.value - shown.value * 100)
        elif claimed.unit not in ("", "%", metric_unit):
            return False
    elif claimed.unit != shown.unit and {claimed.unit, shown.unit} != {"", "rupee"}:
        return False
    return difference <= claimed.tolerance


def _metric_unit(item: EvidenceItem) -> Optional[str]:
    if isinstance(item.value, bool) or not isinstance(item.value, (int, float)):
        return None
    words = (item.metric or "").lower().split("_")
    return "%" if "pct" in words else next(filter(None, map(_unit, words)), "")


# What a count refers to, in the words that follow it and in evidence metric names.
_SUBJECT_RES = {
    "alert": re.compile(r"alert|अलर्ट|सूचना", re.IGNORECASE),
    "rumour": re.compile(r"rumou?r|अफव", re.IGNORECASE),
    "event": re.compile(r"events?\b|events_|घटना", re.IGNORECASE),
}


_NOT_A_COUNT_RE = re.compile(r"pct|percent|rate|ratio|score|index|sentiment|polarity|rank", re.IGNORECASE)


def _subject(text: str) -> Optional[str]:
    found = [(match.start(), name) for name, pattern in _SUBJECT_RES.items() if (match := pattern.search(text))]
    return min(found)[1] if found else None


def _counts_something_else(claimed: _Quantity, item: EvidenceItem) -> bool:
    """True when the text counts alerts, rumours or events but the item counts another, or quotes a count as %."""
    phrase = " ".join(re.split(r"[,;.।]|\s(?:and|आणि|और|व)\s", claimed.after)[0].split()[:4])
    claimed_subject, item_subject = _subject(phrase), _subject(item.metric or "")
    if claimed_subject and not item_subject:
        return bool(_NOT_A_COUNT_RE.search(item.metric or ""))
    return bool(item_subject and (claimed.unit == "%" or (claimed_subject and claimed_subject != item_subject)))


def _same_noun(claimed: _Quantity, shown: _Quantity) -> bool:
    """False when the text counts alerts, rumours or events where the quoted text counts something else."""
    nouns = [" ".join(re.split(r"[,;.।]|\s(?:and|आणि|और|व)\s", q.after)[0].split()[:4]) for q in (claimed, shown)]
    subject = _subject(nouns[0])
    return not subject or not nouns[1] or _subject(nouns[1]) == subject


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


def _cited_in(sentence: str, cited: List[EvidenceItem]) -> List[EvidenceItem]:
    inline = _inline_ids(sentence)
    return [item for item in cited if not inline or item.id in inline]


def _same_district(claimed: _Quantity, districts: FrozenSet[str], owners: FrozenSet[str]) -> bool:
    if not districts or not owners:
        return True
    if claimed.is_date:
        return bool(owners & districts)
    # A number tied to several districts at once cannot be attributed to any of them.
    return len(districts) == 1 and owners == districts


def bind_numbers(answer: str, cited_ids: List[str], evidence_pack: EvidencePack) -> List[Dict[str, Any]]:
    """Match each quantity in the answer to a cited item for the same district.

    Only the entity, metric and value count, because the prompt shows the model nothing
    else from an item. Unsupported quantities, and districts the cited items do not cover,
    get ``evidence: None``.
    """
    cited = [item for item in evidence_pack.items if item.id in cited_ids]
    shown: Dict[str, List[Tuple[FrozenSet[str], List[_Quantity], Optional[str]]]] = {}
    covered: Dict[str, Set[str]] = {}
    for item in cited:
        home = frozenset(_extract_district_mentions(item.entity) or _extract_district_mentions(item.source_id))
        label = f"{item.entity} {(item.metric or '').replace('_', ' ')}"
        parts = _by_district(str(item.value), home)
        shown[item.id] = [(home, _quantities(label), None)]
        shown[item.id] += [(owners, quantities, _metric_unit(item)) for _, owners, quantities in parts]
        covered[item.id] = _extract_district_mentions(f"{item.entity} {item.source_id}").union(
            *(owners for _, owners, _ in parts)
        )

    bound: List[Dict[str, Any]] = []
    for sentence in _SENTENCE_RE.split(answer):
        items = _cited_in(sentence, cited)
        if all(covered[item.id] for item in items):
            foreign = _extract_district_mentions(sentence).difference(*(covered[item.id] for item in items))
            bound.extend({"value": code, "evidence": None} for code in sorted(foreign))

    for sentence, districts, quantities in _by_district(answer):
        items = _cited_in(sentence, cited)
        for claimed in quantities:
            evidence_id = next(
                (
                    item.id
                    for item in _named_metrics(claimed, items)
                    for owners, found, metric_unit in shown[item.id]
                    if _same_district(claimed, districts, owners)
                    and not _counts_something_else(claimed, item)
                    and any(
                        _supports(claimed, quantity, metric_unit) and _same_noun(claimed, quantity) for quantity in found
                    )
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
            f"Verified EvidencePack:\n{evidence_pack.format_for_prompt(MAX_PROMPT_ITEMS)}\n\n"
            "Output ONLY the JSON object."
        )

        payload = {
            "model": model_name,
            "temperature": 0.0,
            "max_tokens": min(MAX_BRIEF_TOKENS, int(settings.COPILOT_MAX_OUTPUT_TOKENS)),
            "response_format": {"type": "json_schema", "json_schema": {"name": "brief", "schema": _BRIEF_SCHEMA}},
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

            if not brief.abstained:
                declared, inline = set(brief.cited_ids), set(_inline_ids(brief.answer))
                known = {it.id for it in evidence_pack.items}
                if not declared or not declared <= known or (inline and inline != declared):
                    logger.warning("Local LLM brief citations were missing, unknown or inconsistent; falling back.")
                    return None
                ungrounded = _ungrounded_numbers(brief.answer, brief.cited_ids, evidence_pack)
                if ungrounded:
                    logger.warning(
                        "Local LLM brief had %d number(s) absent from cited evidence; falling back.",
                        len(ungrounded),
                    )
                    return None
            return brief
        except Exception as exc:
            # The exception text can quote the model's answer, which has not been scope-checked.
            logger.warning("Local LLM synthesis failed (%s); using deterministic fallback.", type(exc).__name__)
            return None
