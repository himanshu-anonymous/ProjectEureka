"""Deterministic Post-Generation Policy & Grounding Guardrail for Nirdeshak Copilot."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import html
import re
import unicodedata
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from pydantic import BaseModel, Field

from eureka.copilot.evidence import EvidenceItem, EvidencePack
from eureka.copilot.hybrid_retriever import resolve_allowed_districts
from eureka.copilot.tools import CopilotPrincipal
from eureka.copilot.verifier import VerificationResult, extract_numbers_from_text, normalize_numerals
from eureka.copilot.viewspec import CalloutSpec, TextSpec, ViewSpec
from eureka.core.reference_data import DISTRICT_ALIASES, DISTRICTS, VALID_DISTRICT_CODES
from eureka.ingestion.district_tagger import extract_district_codes_from_text
from eureka.processor.guardrails import MlPolicyGuardrail

NIRDESHAK_POLICY_VERSION = "nirdeshak-policy-v1"

_CITATION_RE = re.compile(r"\[(E\d+)\]")
_MH_CODE_RE = re.compile(r"(?:\bMH|एम\s?एच)\s*[-\u2010-\u2015\u2212/_]?\s*(\d{1,2})\b", re.IGNORECASE)
_ISO_TS_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
)

_CANONICAL_NAME_LOOKUP: List[Tuple[re.Pattern[str], str]] = []
for _code, _div, _name_en, _name_mr, _former_en in DISTRICTS:
    if _name_en:
        _CANONICAL_NAME_LOOKUP.append(
            (re.compile(r"\b" + re.escape(_name_en.strip().lower()) + r"\b"), _code)
        )
    if _former_en:
        _CANONICAL_NAME_LOOKUP.append(
            (re.compile(r"\b" + re.escape(_former_en.strip().lower()) + r"\b"), _code)
        )


# Former names, Hindi spellings and short forms that inflect like the canonical Marathi names.
_MARATHI_NAME_VARIANTS = {
    "MH-01": ("मुंबई",),
    "MH-04": ("नवी मुंबई",),
    "MH-08": ("सतारा",),
    "MH-09": ("शोलापुर",),
    "MH-14": ("उस्मानाबाद",),
    "MH-17": ("औरंगाबाद", "संभाजीनगर"),
    "MH-25": ("अहमदनगर",),
}
_CASE_ENDING = (
    r"(?:त|तील|तून|तल(?:ा|ी|े|्या)|च(?:ा|ी|े|ं|्या)|ला|स|ने|नी|नं|ना|शी|हून|वर(?:ून|ील)?|कड(?:े|ून|ील)|साठी|"
    r"मध(?:्ये|ील|ून|ल(?:ा|ी|े|्या))|पासून|पर्यंत|जवळ(?:ील)?|लगत|सह|सोबत|प्रमाणे|पेक्षा|बाबत|विषयी|मार्गे|करिता|"
    r"कर(?:ांनी|ांना|ां?च(?:ा|ी|े|्या))?)"
)
_CLITIC = r"(?:ही|च|सुद्धा|देखील)"
# Letters that Marathi and Hindi spellings of one name exchange; short names stay strict to avoid homographs.
_SPELLING_CLASSES = {"ु": "[ुू]", "ू": "[ुू]", "ि": "[िी]", "ी": "[िी]", "ळ": "[ळल]", "ण": "[णन]", "ढ": "[ढड]", "ड": "[ढड]", "ो": "[ोौ]"}


def _fold_devanagari(text: str) -> str:
    """Unify nukta, joiner and nasal spellings: ऱ्या, र्‍या and र्या; ढ़ and ढ; चन्द्र and चंद्र."""
    text = re.sub("[\u093c\u200c\u200d]", "", unicodedata.normalize("NFD", text))
    return re.sub("न्(?=[तथदधटठडढ])|म्(?=[पफबभ])", "ं", text)


def _inflected_name_pattern(name: str) -> re.Pattern[str]:
    """Match a Marathi district name with its oblique stem, case endings and clitics."""
    name = _fold_devanagari(name)

    def _spell(text: str) -> str:
        return "".join(_SPELLING_CLASSES.get(ch, ch) for ch in text) if len(name) >= 5 else text

    forms = [rf"{_spell(name)}(?:[ाे](?={_CASE_ENDING}))?{_CASE_ENDING}{{0,3}}"]
    if name[-1] in "ाे":  # ठाणे -> ठाण्या-, सातारा -> साताऱ्या-
        forms.append(rf"{_spell(name[:-1])}्या{_CASE_ENDING}{{1,3}}")
    if name == "नाशिक":
        forms.append(rf"नाशका{_CASE_ENDING}{{1,3}}")
    # Navi Mumbai lies in Thane and Mumbai Suburban is its own district.
    before, after = ("(?<!नवी )", r"(?!\s+उपनगर)") if name == "मुंबई" else ("", "")
    return re.compile(rf"(?<![\w\u0900-\u097F]){before}(?:{'|'.join(forms)}){_CLITIC}?(?![\w\u0900-\u097F]){after}")


_INFLECTED_NAME_LOOKUP = [
    (_inflected_name_pattern(name), code)
    for code, _div, _name_en, name_mr, _former_en in DISTRICTS
    for name in (name_mr, *_MARATHI_NAME_VARIANTS.get(code, ()))
]

_ROMAN_ENDING = r"(?:m(?:a)?dh(?:y)?(?:e|il|un)|t(?:il|eel|un|oon)?|la|ch(?:a|i|e|ya)|ne|hun|var(?:il)?|sathi)(?:hi|ch)?"


def _romanised_name_pattern(name: str) -> re.Pattern[str]:
    """Match Marathi endings typed in Latin letters: Nashikmadhe, Nagpurat, Punyatil."""
    name = name.lower()
    stems = [rf"{re.escape(name)}(?:a(?=t))?"]
    if name[-1] in "ae":  # Pune -> Punya-, Satara -> Satarya-
        stems.append(rf"{re.escape(name[:-1])}ya")
    before = "(?<!navi )" if name == "mumbai" else ""
    return re.compile(rf"(?<![a-z]){before}(?:{'|'.join(stems)}){_ROMAN_ENDING}(?![a-z])")


# Also cities in other states, so they are withheld here but not used to tag news.
_AMBIGUOUS_SPELLINGS = (("Raigarh", "MH-05"), ("Amaravati", "MH-26"))
_OTHER_SPELLINGS = (
    ("Naashik", "MH-21"), ("Amraoti", "MH-26"), ("Sambhaji Nagar", "MH-17"), ("Ahmed Nagar", "MH-25"), ("Nagar district", "MH-25"),
)
_LATIN_NAMES = [
    (name, code)
    for name, code in (
        *((name, code) for code, _div, name_en, _name_mr, former_en in DISTRICTS for name in (name_en, former_en)),
        *((alias, code) for alias, code, _lang, _kind in DISTRICT_ALIASES),
        *_AMBIGUOUS_SPELLINGS,
        *_OTHER_SPELLINGS,
    )
    if name and name.isascii()
]
_CANONICAL_NAME_LOOKUP.extend(
    (re.compile(rf"\b{name.lower()}\b"), code) for name, code in (*_AMBIGUOUS_SPELLINGS, *_OTHER_SPELLINGS)
)
_ROMANISED_NAME_LOOKUP = [(_romanised_name_pattern(name), code) for name, code in _LATIN_NAMES]
# A name run into the next word, such as NashikRains.
_JOINED_NAME_LOOKUP = [(re.compile(rf"(?<![A-Za-z]){re.escape(name)}(?=[A-Z][a-z])"), code) for name, code in _LATIN_NAMES]
# नगर alone means city, but नगर जिल्हा is the short form of Ahmednagar district.
_NAGAR_DISTRICT_RE = re.compile(r"(?<![\u0900-\u097F])नगर\s+(?:जिल्ह|ज़िल|जिल)")

_POLICE = r"(?:पोली?स|पोलिस|पुलिस|सायबर)"
# Everyday words that share a spelling with a district or taluka name.
_HOMOGRAPH_RE = re.compile(
    rf"{_POLICE}\s+(?!\S+\s+जिल)(?:ठाण|थान)[\u0900-\u097F]*"  # police station, not Thane
    r"|(?<![\u0900-\u097F])(?:वर्धापन|ब[ीि]डी)[\u0900-\u097F]*"  # anniversary, bidi; not Wardha, Beed
    r"|\b(?i:mantralaya|bombay high court|mumbai metropolitan region|pen drives?)\b|(?:मुंबई उच्च न्यायालय|मंत्रालय)[\u0900-\u097F]*"
    # Capitalised Pen and Bid may be the places, so only the lowercase words are excused.
    r"|\b(?:pen|bid)\b(?!\s+(?i:district|taluka|tehsil|city|town)\b)"
)
# Hindi थाने also means police stations, so it needs a district word or a neighbouring district name.
_LISTED = r"\s*(?:,|-|और|तथा|एवं|व)\s*"
_ANY_NAME = "|".join(name_mr for _code, _div, _name_en, name_mr, _former_en in DISTRICTS)
_THANE_HINDI_RE = re.compile(
    rf"थाने(?=\s+(?:जिल|ज़िल|शहर|महानगर|नगर निगम)|{_LISTED}(?:{_ANY_NAME}))|(?P<listed>(?:{_ANY_NAME}){_LISTED})थाने"
)
_MUMBAI_SUBURBAN_RE = re.compile(r"(मुंबई उपनगर)[\u0900-\u097F]+")


def _decode_escapes(text: str) -> str:
    """Undo JSON and HTML escaping so the scanner reads what the officer will see."""
    text = re.sub(r"\\[nrt]", " ", text)
    text = html.unescape(re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text))
    # Invisible characters, emphasis marks inside a word and typographic dashes do not change what is read.
    text = re.sub("[\u00ad\u200b\u2060\ufeff]|(?<=[A-Za-z])[\u200c\u200d]", "", text)
    text = re.sub(r"(?<=[^\W_])(?:\*{1,3}|_{2,3}|`)(?=[^\W_])", "", text)
    return re.sub("[\u2010-\u2015\u2212]", "-", text)


class PolicyGuardrailResult(BaseModel):
    """Auditable outcome from NirdeshakPolicyGuardrail evaluation and enforcement."""

    policy_version: str = NIRDESHAK_POLICY_VERSION
    policy_checks_passed: bool = True
    guardrail_interventions: List[str] = Field(default_factory=list)
    response_text: str = ""
    view_spec: Optional[ViewSpec] = None
    abstained: bool = False
    stripped_citations: List[str] = Field(default_factory=list)
    leaked_districts: List[str] = Field(default_factory=list)
    pii_flags: List[str] = Field(default_factory=list)
    ungrounded_numeric_flagged: bool = False
    modified: bool = False


def _clean_spacing(text: str) -> str:
    """Collapse duplicate horizontal spaces introduced by stripping inline citation chips."""
    lines: List[str] = []
    for line in text.splitlines():
        cleaned = re.sub(r"[ \t]{2,}", " ", line)
        cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
        lines.append(cleaned.rstrip())
    return "\n".join(lines).strip() if text.strip() else ""


def _strip_phantom_citations_from_text(
    text: str,
    verified_ids: Set[str],
) -> Tuple[str, List[str]]:
    """Remove any [E\\d+] citation markers not backed by verified_ids."""
    if not text:
        return "", []
    stripped: List[str] = []

    def _replace(match: re.Match[str]) -> str:
        eid = match.group(1)
        if eid in verified_ids:
            return match.group(0)
        stripped.append(eid)
        return ""

    updated = _CITATION_RE.sub(_replace, text)
    if stripped:
        updated = _clean_spacing(updated)
    return updated, stripped


def _plain(text: str) -> str:
    """Fold full-width letters, accents and underscores: Ｎａｓｈｉｋ, Nāshik, nashik_score."""
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))
    return unicodedata.normalize("NFC", text).replace("_", " ")


def _extract_district_mentions(text: str) -> Set[str]:
    """Extract canonical MH-01..MH-36 district codes from multilingual text."""
    return set(_district_mentions(text)) if text else set()


@lru_cache(maxsize=2048)
def _district_mentions(text: str) -> FrozenSet[str]:
    # Entity linking is slow and evidence repeats the same strings, so each is matched once.
    norm = _HOMOGRAPH_RE.sub(" ", normalize_numerals(_plain(_decode_escapes(text))))
    norm = _MUMBAI_SUBURBAN_RE.sub(r"\1", _THANE_HINDI_RE.sub(lambda m: f"{m['listed'] or ''}ठाणे", norm))
    found: Set[str] = set()

    for match in _MH_CODE_RE.finditer(norm):
        code = f"MH-{int(match.group(1)):02d}"
        if code in VALID_DISTRICT_CODES:
            found.add(code)

    for code in extract_district_codes_from_text(norm):
        if code in VALID_DISTRICT_CODES:
            found.add(code)

    lowered = norm.lower()
    for pattern, code in _CANONICAL_NAME_LOOKUP:
        if pattern.search(lowered):
            found.add(code)
    found.update(code for pattern, code in _ROMANISED_NAME_LOOKUP if pattern.search(lowered))
    found.update(code for pattern, code in _JOINED_NAME_LOOKUP if pattern.search(norm))
    if _NAGAR_DISTRICT_RE.search(norm):
        found.add("MH-25")

    for code, _div, _name_en, name_mr, _former_en in DISTRICTS:
        if name_mr and name_mr in norm:
            found.add(code)

    folded = _fold_devanagari(norm)
    found.update(code for pattern, code in _INFLECTED_NAME_LOOKUP if pattern.search(folded))

    return frozenset(found)


def _extract_numeric_claims_from_text(text: str) -> List[float]:
    """Extract numeric claim values while ignoring MH-XX codes, [E#] chips, and ISO timestamps."""
    if not text:
        return []
    cleaned = _CITATION_RE.sub("", text)
    cleaned = _MH_CODE_RE.sub("", cleaned)
    cleaned = _ISO_TS_RE.sub("", cleaned)
    cleaned = re.sub(r"\[REDACTED_[A-Z_]+\]", "", cleaned)
    # Strip XML/HTML tag punctuation while keeping attribute values readable
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return extract_numbers_from_text(cleaned)


def _walk_and_sanitize_structure(
    obj: Any,
    verified_ids: Set[str],
    pii_flags_out: Set[str],
    stripped_out: List[str],
    *,
    skip_keys: Set[str] = frozenset({"as_of", "component", "source_status"}),
) -> Any:
    """Recursively scrub PII and strip phantom [E\\d+] citations inside ViewSpec dicts."""
    if isinstance(obj, str):
        scrubbed, pii_flags = MlPolicyGuardrail.scrub_pii(obj)
        pii_flags_out.update(pii_flags)
        sanitized, stripped = _strip_phantom_citations_from_text(scrubbed, verified_ids)
        stripped_out.extend(stripped)
        return sanitized
    if isinstance(obj, list):
        return [
            _walk_and_sanitize_structure(
                item, verified_ids, pii_flags_out, stripped_out, skip_keys=skip_keys
            )
            for item in obj
        ]
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            if k in skip_keys:
                out[k] = v
            else:
                out[k] = _walk_and_sanitize_structure(
                    v, verified_ids, pii_flags_out, stripped_out, skip_keys=skip_keys
                )
        return out
    return obj


def _collect_viewspec_strings(obj: Any, *, skip_keys: Set[str] = frozenset({"as_of", "component", "source_status"})) -> List[str]:
    """Collect all user-visible strings from a serialized ViewSpec dictionary."""
    strings: List[str] = []
    if isinstance(obj, str):
        if obj.strip():
            strings.append(obj)
    elif isinstance(obj, list):
        for item in obj:
            strings.extend(_collect_viewspec_strings(item, skip_keys=skip_keys))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in skip_keys:
                continue
            strings.extend(_collect_viewspec_strings(v, skip_keys=skip_keys))
    return strings


def _collect_viewspec_numbers(obj: Any, *, skip_keys: Set[str] = frozenset({"as_of", "component", "source_status", "level"})) -> List[float]:
    """Collect numeric claim values from serialized ViewSpec components."""
    nums: List[float] = []
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        nums.append(float(obj))
    elif isinstance(obj, str):
        nums.extend(_extract_numeric_claims_from_text(obj))
    elif isinstance(obj, list):
        for item in obj:
            nums.extend(_collect_viewspec_numbers(item, skip_keys=skip_keys))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in skip_keys:
                continue
            nums.extend(_collect_viewspec_numbers(v, skip_keys=skip_keys))
    return nums


_EXCERPT_LISTS = frozenset({"hits", "news", "snippets", "topical_snippets", "driving_headlines"})
_HEADLINE_ROWS = frozenset({"daily_series", "peak_inflection_days"})
_EXCERPT_FIELDS = ("district_code", "title", "snippet", "text", "top_headline")


def drop_out_of_scope_excerpts(result: Any, principal: CopilotPrincipal) -> Any:
    """Drop each retrieved excerpt that names a district outside the officer's scope.

    Daily metric rows keep their figures and lose only the offending headline.
    """
    allowed_districts, scope_err = resolve_allowed_districts(principal)
    if not isinstance(result, dict) or (allowed_districts is None and scope_err is None):
        return result

    def _keep(excerpt: Any) -> bool:
        return (
            scope_err is None
            and isinstance(excerpt, dict)
            and _in_scope([excerpt.get(field) for field in _EXCERPT_FIELDS], set(allowed_districts))
        )

    scoped = dict(result)
    for key, value in result.items():
        if key == "data":
            scoped[key] = drop_out_of_scope_excerpts(value, principal)
        elif key in _EXCERPT_LISTS and isinstance(value, list):
            scoped[key] = [excerpt for excerpt in value if _keep(excerpt)]
        elif key in _HEADLINE_ROWS and isinstance(value, list):
            scoped[key] = [row if _keep(row) else {**row, "top_headline": ""} for row in value]
    return scoped


def _in_scope(node: Any, allowed: Set[str]) -> bool:
    if isinstance(node, dict):
        return all(_in_scope(key, allowed) and _in_scope(value, allowed) for key, value in node.items())
    if isinstance(node, (list, tuple, set)):
        return all(_in_scope(entry, allowed) for entry in node)
    return not isinstance(node, str) or _extract_district_mentions(node) <= allowed


def _prune_out_of_scope(node: Any, allowed: Set[str]) -> Any:
    """Drop fields and list entries that name a district outside the allowed set."""
    if isinstance(node, list):
        return [
            _prune_out_of_scope(entry, allowed)
            for entry in node
            if isinstance(entry, list) or _in_scope(entry, allowed)
        ]
    if isinstance(node, dict):
        return {
            key: _prune_out_of_scope(value, allowed)
            for key, value in node.items()
            if _in_scope(str(key), allowed) and (isinstance(value, list) or _in_scope(value, allowed))
        }
    return node


# Identifiers and links are opaque; redacting digit runs inside them would break UI lookups.
_EVIDENCE_REFERENCE_KEYS = frozenset(
    {"id", "as_of", "source_status", "source_table", "source_id", "source_url", "url", "event_id", "evidence_id"}
)


def sanitize_evidence_pack(pack: EvidencePack, principal: CopilotPrincipal) -> EvidencePack:
    """Remove out-of-scope evidence and scrub PII, keeping the payload shape and surviving IDs."""
    allowed_districts, scope_err = resolve_allowed_districts(principal)
    items = pack.to_dict_list()
    if allowed_districts is not None or scope_err:
        allowed = set() if scope_err else set(allowed_districts)
        items = [
            {**item, "raw_data": _prune_out_of_scope(item["raw_data"], allowed)}
            for item in items
            if _in_scope({key: value for key, value in item.items() if key != "raw_data"}, allowed)
        ]
    clean_items = _walk_and_sanitize_structure(
        items, {item["id"] for item in items}, set(), [], skip_keys=_EVIDENCE_REFERENCE_KEYS
    )
    return pack.model_copy(update={"items": [EvidenceItem.model_validate(item) for item in clean_items]})


class NirdeshakPolicyGuardrail:
    """Deterministic post-generation policy, grounding, RBAC, and PII guardrail."""

    policy_version: str = NIRDESHAK_POLICY_VERSION

    def __init__(self, *, policy_version: str = NIRDESHAK_POLICY_VERSION) -> None:
        self.policy_version = policy_version

    def evaluate_and_enforce(
        self,
        *,
        response_text: str,
        principal: Optional[CopilotPrincipal] = None,
        evidence_pack: Optional[EvidencePack] = None,
        view_spec: Optional[ViewSpec] = None,
        verification_result: Optional[VerificationResult] = None,
        abstained: Optional[bool] = None,
    ) -> PolicyGuardrailResult:
        """Apply PII scrubbing, citation grounding, RBAC leak detection, and numeric integrity checks."""
        is_abstained = (
            bool(abstained)
            if abstained is not None
            else (bool(verification_result.abstained) if verification_result is not None else False)
        )

        if evidence_pack is not None:
            verified_ids: Set[str] = {
                str(it.id) for it in evidence_pack.items if getattr(it, "id", None)
            }
        elif verification_result is not None:
            verified_ids = {str(eid) for eid in (verification_result.evidence_pack_ids or [])}
        else:
            verified_ids = set()

        interventions: List[str] = []
        pii_flags_set: Set[str] = set()
        stripped_citations: List[str] = []
        leaked_districts: List[str] = []
        ungrounded_numeric_flagged = False

        # 1. PII Scrubbing + 2. Citation Grounding Gate on response_text
        scrubbed_text, text_pii_flags = MlPolicyGuardrail.scrub_pii(response_text or "")
        pii_flags_set.update(text_pii_flags)
        clean_text, text_stripped = _strip_phantom_citations_from_text(scrubbed_text, verified_ids)
        stripped_citations.extend(text_stripped)

        # Sanitize ViewSpec structured blocks
        clean_view_spec = view_spec
        if view_spec is not None:
            raw_dump = view_spec.model_dump()
            sanitized_dump = _walk_and_sanitize_structure(
                raw_dump, verified_ids, pii_flags_set, stripped_citations
            )
            clean_view_spec = ViewSpec.model_validate(sanitized_dump)

        # Sanitize VerificationResult claims and messages
        if verification_result is not None:
            for claim in verification_result.claims:
                c_text, c_pii = MlPolicyGuardrail.scrub_pii(claim.text)
                pii_flags_set.update(c_pii)
                c_text, c_stripped = _strip_phantom_citations_from_text(c_text, verified_ids)
                stripped_citations.extend(c_stripped)
                claim.text = c_text
                known = [eid for eid in claim.evidence if eid in verified_ids]
                if claim.evidence and not known and claim.status == "verified":
                    claim.status = "flagged"
                    claim.flag_reason = "Cited evidence is not available in the evidence pack."
                claim.evidence = known
                claim.numbers = [
                    n for n in claim.numbers if isinstance(n, dict) and n.get("evidence") in verified_ids
                ]
            verification_result.gaps = [
                MlPolicyGuardrail.scrub_pii(g)[0] for g in verification_result.gaps
            ]
            verification_result.what_was_found = [
                MlPolicyGuardrail.scrub_pii(w)[0] for w in verification_result.what_was_found
            ]
            verification_result.what_is_missing = [
                MlPolicyGuardrail.scrub_pii(m)[0] for m in verification_result.what_is_missing
            ]

        if pii_flags_set:
            interventions.extend(sorted(pii_flags_set))

        unique_stripped = sorted(set(stripped_citations))
        if unique_stripped:
            interventions.append(f"phantom_citation_stripped:{','.join(unique_stripped)}")

        # 3. RBAC Scope Leak Scanner (fail closed on unauthorized mentions including refusals)
        if principal is not None:
            allowed_districts, scope_err = resolve_allowed_districts(principal)
            if not (allowed_districts is None and scope_err is None):
                allowed_set = set() if scope_err else {d.upper() for d in allowed_districts}
                mentioned: Set[str] = _extract_district_mentions(clean_text)
                if clean_view_spec is not None:
                    if clean_view_spec.district_code:
                        mentioned.add(clean_view_spec.district_code.upper())
                    for s in _collect_viewspec_strings(clean_view_spec.model_dump()):
                        mentioned.update(_extract_district_mentions(s))
                if verification_result is not None:
                    for s in (
                        *(claim.text for claim in verification_result.claims),
                        *verification_result.gaps,
                        *verification_result.follow_ups,
                        *verification_result.suggested_questions,
                        *verification_result.what_was_found,
                        *verification_result.what_is_missing,
                    ):
                        mentioned.update(_extract_district_mentions(s))
                leaked_districts = sorted(mentioned - allowed_set)
                if leaked_districts:
                    is_abstained = True
                    interventions.append("rbac_scope_leak_blocked")
                    restricted_msg = (
                        "Access Restricted: Generated output referenced district scope outside "
                        "your authorized clearance and was blocked."
                    )
                    restricted_markup = (
                        "### Access Restricted\n\n"
                        "**What was found:**\n"
                        "- Authorized scope verification prevented cross-scope disclosure.\n\n"
                        "**What is missing:**\n"
                        f"- {restricted_msg}"
                    )
                    clean_view_spec = ViewSpec(
                        title="Access Restricted",
                        as_of=datetime.now(timezone.utc).isoformat(),
                        source_status="unavailable",
                        district_code=principal.district_code if principal else None,
                        fallback=True,
                        components=[
                            CalloutSpec(type="critical", message=restricted_msg),
                            TextSpec(content=restricted_markup),
                        ],
                    )
                    clean_text = f"{restricted_markup}\n\n{clean_view_spec.to_openui_lang()}"

                    if evidence_pack is not None:
                        evidence_pack.items = []
                    if verification_result is not None:
                        verification_result.abstained = True
                        verification_result.abstention_reason = "RBAC Scope Leak Blocked"
                        verification_result.claims = []
                        verification_result.gaps = []
                        verification_result.follow_ups = []
                        verification_result.confidence = "Low"
                        verification_result.evidence_pack_ids = []
                        verification_result.what_was_found = [
                            "Authorized scope verification prevented cross-scope disclosure."
                        ]
                        verification_result.what_is_missing = [restricted_msg]
                        verification_result.suggested_questions = []

        # 4. Numeric & Abstention Integrity when evidence_pack is empty on non-abstained responses
        has_evidence = bool(evidence_pack is not None and evidence_pack.items)
        if not is_abstained and not has_evidence:
            numeric_hits = _extract_numeric_claims_from_text(clean_text)
            if not numeric_hits and clean_view_spec is not None:
                numeric_hits = _collect_viewspec_numbers(
                    {"components": clean_view_spec.model_dump().get("components", [])}
                )
            if not numeric_hits and verification_result is not None:
                for claim in verification_result.claims:
                    if claim.numbers or _extract_numeric_claims_from_text(claim.text):
                        numeric_hits.append(1.0)
                        break

            if numeric_hits:
                ungrounded_numeric_flagged = True
                interventions.append("ungrounded_numeric_claims_empty_evidence")
                if verification_result is not None:
                    verification_result.confidence = "Low"
                    for claim in verification_result.claims:
                        if claim.numbers or _extract_numeric_claims_from_text(claim.text):
                            claim.status = "flagged"
                            claim.flag_reason = (
                                claim.flag_reason
                                or "Unsupported numeric claim with empty evidence pack."
                            )
                    gap_msg = "Unsupported numeric claims detected with empty evidence pack."
                    if gap_msg not in verification_result.gaps:
                        verification_result.gaps.append(gap_msg)

        modified = bool(pii_flags_set or unique_stripped or leaked_districts)
        return PolicyGuardrailResult(
            policy_version=self.policy_version,
            policy_checks_passed=(len(interventions) == 0),
            guardrail_interventions=interventions,
            response_text=clean_text,
            view_spec=clean_view_spec,
            abstained=is_abstained,
            stripped_citations=unique_stripped,
            leaked_districts=leaked_districts,
            pii_flags=sorted(pii_flags_set),
            ungrounded_numeric_flagged=ungrounded_numeric_flagged,
            modified=modified,
        )
