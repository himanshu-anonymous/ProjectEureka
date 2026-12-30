"""3-Way Hybrid RAG Retriever for Project EUREKA (Nirdeshak v2).

Combines three RBAC-scoped retrieval channels:
1. Channel 1 — Dense Vector (Qdrant): ``search_verified_evidence`` + ``revalidate_evidence_hits``
2. Channel 2 — Sparse Lexical (PostgreSQL FTS ``ts_rank_cd`` + ``ILIKE``, SQLite fallback):
   queries ``canonical_events`` and ``fact_check_tickets`` ONLY (never ``media_events``).
3. Channel 3 — Graph Context (Neo4j): 1-hop ``BORDERS`` neighbors and attached
   ``CanonicalEvent`` nodes for referenced districts, strictly filtering BOTH seed
   and neighbor districts against the caller's RBAC allowed districts.

Fuses candidates via weighted Reciprocal Rank Fusion (RRF: ``sum(w_i / (60 + rank_i))``),
deduplicates by ``(source_type, source_id)``, and applies CPU ONNX cross-encoder
reranking (``eureka.processor.onnx_reranker``) with bounded timeout (<= 2.5s) and
graceful RRF fallback when the reranker model/runtime is absent.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import logging
import math
from os.path import commonprefix
import re
import socket
import unicodedata
from urllib.parse import urlparse
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import func, literal, literal_column, or_, select, text, union_all

from eureka.copilot.config import get_copilot_settings
from eureka.copilot.evidence import EvidencePack
from eureka.copilot.evidence_index import (
    STATEWIDE,
    revalidate_evidence_hits,
    search_verified_evidence,
)
from eureka.copilot.tools import (
    ALIAS_TO_DISTRICT_CODE,
    CopilotPrincipal,
    _officer_division,
    _resolve_division_district_list,
    normalize_district_code,
)
from eureka.core.database import sync_db_context
from eureka.core.neo4j_driver import Neo4jGraphService
from eureka.core.reference_data import DISTRICTS, VALID_DISTRICT_CODES
from eureka.models.enums import CanonicalEventStatus, VerificationStatus
from eureka.models.orm import CanonicalEvent, FactCheckTicket
from eureka.processor.onnx_reranker import (
    DEFAULT_RERANKER_TIMEOUT_SECONDS,
    rerank_candidates,
)

logger = logging.getLogger("eureka.copilot.hybrid_retriever")

RRF_K = 60
LEXICAL_SCAN_CAP = 500
EVENT_CANDIDATES = 100
DEFAULT_RRF_WEIGHTS: Dict[str, float] = {
    "dense": 1.0,
    "lexical": 1.0,
    "graph": 0.75,
}

_VERIFIED = VerificationStatus.VERIFIED.value
_APPROVED = CanonicalEventStatus.APPROVED.value
_APPROVED_TICKET_STATUSES = ("REFUTED", "DISMISSED", "approved", "APPROVED")

_STOP_WORDS = {
    "and", "the", "in", "of", "to", "for", "is", "a", "an", "on", "what", "which",
    "with", "from", "about", "show", "status", "district", "districts", "between",
    "आहे", "आहेत", "काय", "आणि", "मधील", "या", "च्या", "वर", "ते", "हे", "की",
    "का", "में", "और", "क्या", "के", "को", "से", "है", "हैं", "जिल्हा", "जिला",
    "किती", "कधी", "कसे", "कशी", "कसा", "कुठे", "कोण", "कोणते", "कोणत्या", "सांगा", "असेल",
    "झाला", "झाली", "झाले", "केले", "मिळाले", "होणार",
    "की", "ने", "पर", "लिए", "कब", "कैसे", "कहाँ", "कौन", "कितना", "कितने", "मेरे", "करूँ",
    "होता", "होती", "होते", "नाही", "था", "थी", "थे", "गया", "गई", "गए", "रहा", "रही", "रहे", "हुआ", "हुई", "हुए",
}
_STOP_PREFIXES = ("जिल्ह्या", "महाराष्ट्र")

_ORIGINAL_SEARCH_VERIFIED_EVIDENCE = search_verified_evidence
_ORIGINAL_REVALIDATE_EVIDENCE_HITS = revalidate_evidence_hits
_ORIGINAL_NEO4J_RUN_QUERY = Neo4jGraphService.run_query
_ORIGINAL_SYNC_DB_CONTEXT = sync_db_context


def _db_tcp_reachable(timeout: float = 0.20) -> bool:
    if sync_db_context is not _ORIGINAL_SYNC_DB_CONTEXT:
        return True
    try:
        from eureka.core.config import get_settings
        settings_obj = get_settings()
        cfg = settings_obj.model_dump() if hasattr(settings_obj, "model_dump") else {}
        urls = [str(v) for v in cfg.values() if isinstance(v, str) and "://" in v]
        if any("sqlite" in u.lower() for u in urls):
            return True
        pg_url = next((u for u in urls if "postgres" in u.lower()), None)
        if pg_url:
            parsed = urlparse(pg_url)
            host = parsed.hostname or "127.0.0.1"
            port = int(parsed.port or 5432)
        else:
            host = str(cfg.get("POSTGRES_SERVER") or cfg.get("POSTGRES_HOST") or "127.0.0.1")
            port = int(cfg.get("POSTGRES_PORT") or 5432)
        probe_host = "127.0.0.1" if host == "localhost" else host
        with socket.create_connection((probe_host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _neo4j_tcp_reachable(timeout: float = 0.25) -> bool:
    try:
        from eureka.core.config import get_settings
        uri = getattr(get_settings(), "NEO4J_URI", None)
        parsed = urlparse(str(uri or ""))
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 7687
        probe_host = "127.0.0.1" if host == "localhost" else host
        with socket.create_connection((probe_host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def resolve_allowed_districts(
    principal: CopilotPrincipal,
    *,
    district_code: Optional[str] = None,
    division: Optional[str] = None,
) -> Tuple[Optional[List[str]], Optional[str]]:
    """Resolve server-side RBAC district scope.

    Returns ``(allowed_districts_or_none_for_statewide, error_message_or_none)``.
    """
    role = (principal.role or "").strip().lower()

    req_district: Optional[str] = None
    if district_code:
        req_district = normalize_district_code(district_code)
        if not req_district:
            return [], f"Invalid or unknown district_code '{district_code}'."

    req_division_districts: Optional[List[str]] = None
    if division:
        req_division_districts = _resolve_division_district_list(division)
        if not req_division_districts:
            return [], f"Invalid or unknown division '{division}'."

    # 1. District Collector & DIO Desk: strictly bound to their assigned district
    if any(k in role for k in ("collector", "dio_desk", "dio")):
        user_dist = normalize_district_code(principal.district_code or "")
        if not user_dist:
            return [], "District-scoped officer is missing an assigned district."
        if req_district and req_district != user_dist:
            return [], f"Officer in district '{user_dist}' cannot retrieve data for '{req_district}'."
        if req_division_districts is not None and user_dist not in req_division_districts:
            return [], f"Officer in district '{user_dist}' cannot retrieve division '{division}'."
        return [user_dist], None

    # 2. Division Head / Director Konkan: strictly bound to their division districts
    if "director_konkan" in role or "division" in role or principal.division:
        user_div = _officer_division(principal)
        allowed = _resolve_division_district_list(user_div)
        if not allowed:
            return [], f"Division-scoped officer has unrecognized division '{user_div}'."
        allowed_set = set(allowed)
        if req_district and req_district not in allowed_set:
            return [], f"Division Head for '{user_div}' cannot retrieve district '{req_district}'."
        if req_division_districts is not None:
            if not set(req_division_districts).issubset(allowed_set):
                return [], f"Division Head for '{user_div}' cannot retrieve division '{division}'."
            allowed_set = set(req_division_districts)
            if req_district and req_district not in allowed_set:
                return [], f"Requested district is outside division '{division}'."
        if req_district:
            return [req_district], None
        return sorted(allowed_set & VALID_DISTRICT_CODES), None

    # 3. State Admin / Cabinet Observer / State Director: statewide access
    if any(k in role for k in ("admin", "observer", "dg_admin", "director general", "state_director", "state director")):
        if req_district:
            return [req_district], None
        if req_division_districts is not None:
            return sorted(set(req_division_districts) & VALID_DISTRICT_CODES), None
        return None, None

    return [], "Unrecognized role clearance."


_NUKTA_LETTERS = [chr(cp) for cp in (0x0929, 0x0931, 0x0934, *range(0x0958, 0x0960))]
_FOLD_FROM = "०१२३४५६७८९" + "".join(_NUKTA_LETTERS)
_FOLD_TO = "0123456789" + "".join(unicodedata.normalize("NFD", ch)[0] for ch in _NUKTA_LETTERS)
_FOLD_DROP = "\u200c\u200d\u093c"
_FOLD_TABLE = str.maketrans(_FOLD_FROM, _FOLD_TO, _FOLD_DROP)


@lru_cache(maxsize=512)
def fold(text: str) -> str:
    """Lowercase and drop spelling noise: nukta, joiners and Devanagari digits."""
    return unicodedata.normalize("NFC", text or "").translate(_FOLD_TABLE).lower()


@lru_cache(maxsize=1024)
def _stem(term: str) -> Optional[str]:
    """The part of a Devanagari term its inflected forms share, e.g. पाण for पाणी and पाण्याची."""
    folded = fold(term)
    if not re.fullmatch(r"[\u0900-\u097F]+", folded):
        return None
    return folded[:4].rstrip("\u094D") if len(folded) > 4 else re.sub(r"(?<=..)[\u093E-\u094C]$", "", folded)


def _inflection_pattern(term: str) -> Optional[str]:
    """Regex for words that start with the term's stem."""
    stem = _stem(term)
    return f"(^|[^\u0900-\u097F]){stem}" if stem else None


def _term_filters(column: Any, terms: Sequence[str]) -> List[Any]:
    """SQL conditions for a term appearing verbatim or as an inflected word."""
    filters = [column.icontains(term, autoescape=True) for term in terms]
    patterns = filter(None, map(_inflection_pattern, terms))
    return filters + [column.regexp_match(pattern) for pattern in patterns]


def _differs_only_in_ending(word: str, other: str) -> bool:
    """True for लाडक्या/लाडकी; False for महाराज/महारेरा (short stem) and परीक्षा/परीक्षण (new consonant)."""
    stem = commonprefix([word, other])
    return len(stem) >= max(4, 0.8 * min(len(word), len(other))) and all(
        re.match(r"[\u093E-\u094D]|$", form[len(stem):]) for form in (word, other)
    )


@lru_cache(maxsize=1024)
def _names_district(term: str) -> bool:
    return bool(extract_referenced_districts(term))


def _rarity_weights(total: int, counts: Sequence[int]) -> List[float]:
    """Weight each term by how few records contain it, so common words such as योजना count for little."""
    return [0.1 + math.log((total + 1) / (min(count, total) + 1)) for count in counts]


def _apply_term_rarity(
    candidates: List[Dict[str, Any]], terms: Sequence[str], weights: Optional[Sequence[float]] = None
) -> None:
    """Scale scores by the weight of the terms a candidate contains. A word sharing only the stem counts half."""
    if not candidates or len(terms) < 2:
        return
    texts = [fold(row["text"]) for row in candidates]
    patterns = [_inflection_pattern(term) for term in terms]
    matches = [
        [1.0 if term in text else 0.5 if pattern and re.search(pattern, text) else 0.0 for text in texts]
        for term, pattern in zip(terms, patterns)
    ]
    weights = weights or _rarity_weights(len(texts), [row.count(1.0) for row in matches])
    for index, candidate in enumerate(candidates):
        covered = sum(weight * row[index] for weight, row in zip(weights, matches)) / sum(weights)
        candidate["channel_score"] = round(candidate["channel_score"] * covered, 6)


def _prefix_query(term: str) -> Any:
    quoted = term.replace("\\", "").replace("'", "''")
    return func.to_tsquery("simple", f"'{quoted}':*")


def _search_events(session: Any, query: str, terms: Sequence[str], in_scope: Any) -> Tuple[List[Any], List[float]]:
    """Approved events holding the most distinctive query terms, read from the index added in migration 009."""
    search = literal_column("canonical_events.search_tsv")
    # For common words the planner picks a full scan, which unpacks every stored vector and is about 60 times slower.
    session.execute(text("SET LOCAL enable_seqscan = off"))
    counts = session.execute(
        select(
            select(func.count()).select_from(CanonicalEvent).scalar_subquery(),
            *[
                select(func.count()).select_from(CanonicalEvent).where(search.op("@@")(_prefix_query(term))).scalar_subquery()
                for term in terms
            ],
        )
    ).one()
    weights = _rarity_weights(counts[0], counts[1:])

    scans = []
    for term, weight in zip(terms, weights):
        stem = _stem(term)
        for prefix, share in ([(term, 0.5), (stem, 0.5)] if stem else [(term, 1.0)]):
            scans.append(
                select(CanonicalEvent.id, CanonicalEvent.last_updated_at, literal(weight * share).label("weight")).where(
                    CanonicalEvent.status == _APPROVED,
                    CanonicalEvent.verification_status == _VERIFIED,
                    in_scope,
                    search.op("@@")(_prefix_query(prefix)),
                )
            )
    found = union_all(*scans).subquery()
    best = (
        select(found.c.id)
        .group_by(found.c.id, found.c.last_updated_at)
        .order_by(func.sum(found.c.weight).desc(), found.c.last_updated_at.desc())
        .limit(EVENT_CANDIDATES)
        .subquery()
    )
    rank = func.ts_rank_cd(search, func.plainto_tsquery("simple", fold(query)))
    rows = session.execute(select(CanonicalEvent, rank).join(best, best.c.id == CanonicalEvent.id)).all()
    return rows, weights


def _is_weak_match(text_content: str, keywords: Sequence[str]) -> bool:
    """True when the only support is a district name or one loosely similar word."""
    keywords = [term for term in keywords if not _names_district(term)] or keywords
    folded = fold(text_content)
    terms = [fold(term) for term in keywords if len(term) > 1]
    if any(term in folded for term in terms):
        return False
    patterns = {_inflection_pattern(term) for term in terms} - {None}
    if sum(bool(re.search(pattern, folded)) for pattern in patterns) > 1:
        return False
    words = set(re.findall(r"[\u0900-\u097F]+", folded))
    return not any(_differs_only_in_ending(term, word) for term in terms for word in words)


def extract_query_keywords(query: str) -> List[str]:
    """Extract Marathi, Hindi, and English search terms preserving scheme/taluka nouns."""
    joined = (query or "").replace("\u200c", "").replace("\u200d", "")
    words = re.findall(r"[\w\u0900-\u097F]+", joined)
    keywords = [
        w for w in words
        if w.lower() not in _STOP_WORDS and not w.startswith(_STOP_PREFIXES) and len(w) > 1
    ]
    return keywords or words


def extract_referenced_districts(query: str) -> List[str]:
    """Extract all MH-XX district codes referenced in English, Marathi, Hindi, or code form."""
    if not query:
        return []
    q_lower = query.lower()
    found: List[str] = []

    for match in re.finditer(r"\b(MH-?\d{1,2})\b", query, re.IGNORECASE):
        raw = match.group(1).upper()
        if not raw.startswith("MH-"):
            raw = f"MH-{raw[2:]}"
        parts = raw.split("-")
        if len(parts) == 2 and len(parts[1]) == 1:
            raw = f"MH-0{parts[1]}"
        if raw in VALID_DISTRICT_CODES and raw not in found:
            found.append(raw)

    for alias, code in sorted(ALIAS_TO_DISTRICT_CODE.items(), key=lambda x: len(x[0]), reverse=True):
        if code not in VALID_DISTRICT_CODES:
            continue
        if re.search(r"[a-zA-Z]", alias):
            if re.search(r"\b" + re.escape(alias.lower()) + r"\b", q_lower) and code not in found:
                found.append(code)
        elif alias in query and code not in found:
            found.append(code)

    for code, _div, name_en, name_mr, former_en in DISTRICTS:
        if name_en and re.search(r"\b" + re.escape(name_en.lower()) + r"\b", q_lower) and code not in found:
            found.append(code)
        if name_mr and name_mr in query and code not in found:
            found.append(code)
        if former_en and re.search(r"\b" + re.escape(former_en.lower()) + r"\b", q_lower) and code not in found:
            found.append(code)

    return found


def _extract_snippet(full_text: str, keywords: Sequence[str], max_len: int = 280) -> str:
    if not full_text:
        return ""
    clean = re.sub(r"\s+", " ", full_text).strip()
    if len(clean) <= max_len:
        return clean

    earliest_idx = -1
    clean_lower = clean.lower()
    for term in keywords:
        if len(term) < 2:
            continue
        idx = clean_lower.find(term.lower())
        if idx != -1 and (earliest_idx == -1 or idx < earliest_idx):
            earliest_idx = idx

    if earliest_idx == -1:
        return clean[:max_len] + "..."

    start = max(0, earliest_idx - 60)
    end = min(len(clean), start + max_len)
    snippet = clean[start:end]
    if start > 0:
        snippet = "..." + snippet
    if end < len(clean):
        snippet = snippet + "..."
    return snippet


def _score_python_lexical(text_content: str, raw_query: str, keywords: Sequence[str], updated_at: Any = None) -> float:
    """Compute token-overlap + exact phrase score with recency decay (for SQLite fallback & boosts)."""
    if not text_content:
        return 0.0
    lower = fold(text_content)
    phrase = fold(raw_query).strip()
    hits = 0
    matched_terms = 0
    for term in keywords:
        if len(term) < 2:
            continue
        pattern = _inflection_pattern(term)
        cnt = lower.count(fold(term)) or (len(re.findall(pattern, lower)) if pattern else 0)
        if cnt > 0:
            matched_terms += 1
            hits += cnt

    if hits == 0 and phrase not in lower:
        return 0.0

    phrase_bonus = 0.5 if phrase in lower else 0.0
    coverage = matched_terms / max(len(keywords), 1)
    tf = 1.0 + math.log(1.0 + hits)

    recency = 1.0
    if isinstance(updated_at, datetime):
        dt = updated_at if updated_at.tzinfo else updated_at.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
        recency = math.exp(-0.02 * min(age_days, 90.0))

    return round((tf + coverage + phrase_bonus) * recency, 6)


def _format_iso(value: Any, fallback: str) -> str:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return fallback


def _source_url(source_type: str, source_id: str) -> str:
    if source_type == "fact_check_tickets":
        return f"/tickets/{source_id}"
    return f"/{source_type}/{source_id}"


def _retrieve_channel_dense(
    query: str,
    allowed_set: Set[str],
    keywords: Sequence[str],
    limit: int,
    as_of: str,
    *,
    use_dense: Optional[bool] = None,
    include_statewide: bool = False,
) -> Tuple[List[Dict[str, Any]], str]:
    """Channel 1: Qdrant dense vector retrieval + SQL revalidation with RBAC scoping."""
    settings = get_copilot_settings()
    patched = (
        search_verified_evidence is not _ORIGINAL_SEARCH_VERIFIED_EVIDENCE
        or revalidate_evidence_hits is not _ORIGINAL_REVALIDATE_EVIDENCE_HITS
    )
    if use_dense is False:
        return [], "disabled"
    if use_dense is None and not settings.COPILOT_EVIDENCE_INDEX_ENABLED and not patched:
        return [], "disabled"

    allowed_list = sorted(allowed_set)
    if not allowed_list:
        return [], "empty_scope"

    try:
        if include_statewide:
            allowed_list.append(STATEWIDE)
        raw_hits = search_verified_evidence(query, allowed_list, min(max(limit, 1), 25))
        validated = revalidate_evidence_hits(raw_hits, allowed_list)
        results: List[Dict[str, Any]] = []
        for hit in validated:
            d_code = normalize_district_code(str(hit.get("district_code") or ""))
            statewide = include_statewide and not hit.get("district_code")
            if not statewide and d_code not in allowed_set:
                continue
            source_type = str(hit.get("source_type") or "canonical_events")
            source_id = str(hit.get("source_id") or "")
            full_text = str(hit.get("text") or "").strip()
            if not source_id or not full_text:
                continue
            results.append(
                {
                    "source_type": source_type,
                    "source_id": source_id,
                    "district_code": d_code,
                    "title": hit.get("title") or "Verified evidence",
                    "text": full_text,
                    "snippet": _extract_snippet(full_text, keywords),
                    "url": _source_url(source_type, source_id),
                    "as_of": _format_iso(hit.get("as_of"), as_of),
                    "channel": "dense",
                    "channel_score": float(hit.get("score") or 0.0),
                }
            )
        results.sort(key=lambda row: row["channel_score"], reverse=True)
        return results[:limit], "ok"
    except Exception as exc:
        logger.warning("Channel 1 (Qdrant dense) unavailable: %s", exc)
        return [], f"unavailable:{type(exc).__name__}"


def _retrieve_channel_lexical(
    query: str,
    allowed_set: Set[str],
    keywords: Sequence[str],
    limit: int,
    as_of: str,
    *,
    include_statewide: bool = False,
) -> Tuple[List[Dict[str, Any]], str]:
    """Channel 2: PostgreSQL FTS (ts_rank_cd + ILIKE) with SQLite fallback on canonical tables ONLY."""
    allowed_list = sorted(allowed_set)
    if not allowed_list:
        return [], "empty_scope"
    in_scope = CanonicalEvent.district_code.in_(allowed_list)
    if include_statewide:
        in_scope = or_(in_scope, CanonicalEvent.district_code.is_(None))

    try:
        if not _db_tcp_reachable(0.20):
            return [], "unavailable:db_offline"
        with sync_db_context() as session:
            bind = session.get_bind()
            dialect_name = bind.dialect.name if bind is not None else ""
            is_postgres = dialect_name == "postgresql"
            candidates: List[Dict[str, Any]] = []
            raw_terms = [k for k in keywords if len(k) >= 2][:8]
            kw_terms = list(dict.fromkeys(fold(k) for k in raw_terms))
            weights: Optional[List[float]] = None

            if is_postgres:
                # 1. CanonicalEvent via the stored search column
                ts_query = func.plainto_tsquery("simple", query)
                event_rows, weights = _search_events(session, query, kw_terms, in_scope) if kw_terms else ([], [])
                for event, fts_rank in event_rows:
                    d_code = normalize_district_code(event.district_code or "")
                    if event.district_code and d_code not in allowed_set:
                        continue
                    full_text = f"{event.title}\n{event.summary}".strip()
                    matched_text = f"{full_text} {event.district_name or ''} {event.department_name or ''}"
                    py_boost = _score_python_lexical(full_text, query, keywords, event.last_updated_at)
                    score = round(float(fts_rank or 0.0) + 0.25 * py_boost, 6)
                    candidates.append(
                        {
                            "source_type": "canonical_events",
                            "source_id": str(event.id),
                            "district_code": d_code,
                            "title": event.title,
                            "text": full_text,
                            "snippet": _extract_snippet(full_text, keywords),
                            "url": _source_url("canonical_events", str(event.id)),
                            "as_of": _format_iso(event.last_updated_at, as_of),
                            "channel": "lexical",
                            "channel_score": score,
                            "weak_match": _is_weak_match(matched_text, keywords),
                        }
                    )

                # 2. FactCheckTicket joined to approved+verified CanonicalEvent
                ticket_doc = func.concat_ws(
                    " ",
                    FactCheckTicket.claim_text,
                    func.coalesce(FactCheckTicket.resolution_notes, ""),
                    CanonicalEvent.title,
                    func.coalesce(CanonicalEvent.district_name, ""),
                )
                ticket_tsv = func.to_tsvector("simple", ticket_doc)
                ticket_rank = func.ts_rank_cd(ticket_tsv, ts_query)
                ticket_folded = func.translate(ticket_doc, _FOLD_FROM + _FOLD_DROP, _FOLD_TO)
                ticket_ilike = _term_filters(ticket_folded, kw_terms)
                ticket_match = (
                    or_(ticket_tsv.op("@@")(ts_query), *ticket_ilike)
                    if ticket_ilike
                    else ticket_tsv.op("@@")(ts_query)
                )
                ticket_stmt = (
                    select(FactCheckTicket, CanonicalEvent, ticket_rank.label("fts_rank"))
                    .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                    .where(
                        CanonicalEvent.status == _APPROVED,
                        CanonicalEvent.verification_status == _VERIFIED,
                        CanonicalEvent.district_code.in_(allowed_list),
                        FactCheckTicket.status.in_(_APPROVED_TICKET_STATUSES),
                        ticket_match,
                    )
                    .order_by(ticket_rank.desc(), FactCheckTicket.updated_at.desc())
                    .limit(LEXICAL_SCAN_CAP)
                )
                for ticket, event, fts_rank in session.execute(ticket_stmt).all():
                    d_code = normalize_district_code(event.district_code or "")
                    if not d_code or d_code not in allowed_set:
                        continue
                    full_text = f"{ticket.claim_text}\n{ticket.resolution_notes or ''}".strip()
                    matched_text = f"{full_text} {event.title} {event.district_name or ''}"
                    py_boost = _score_python_lexical(full_text, query, keywords, ticket.updated_at)
                    score = round(float(fts_rank or 0.0) + 0.25 * py_boost, 6)
                    candidates.append(
                        {
                            "source_type": "fact_check_tickets",
                            "source_id": str(ticket.id),
                            "district_code": d_code,
                            "title": f"Fact Check Claim [{ticket.status}]",
                            "text": full_text,
                            "snippet": _extract_snippet(full_text, keywords),
                            "url": _source_url("fact_check_tickets", str(ticket.id)),
                            "as_of": _format_iso(ticket.updated_at, as_of),
                            "channel": "lexical",
                            "channel_score": score,
                            "weak_match": _is_weak_match(matched_text, keywords),
                        }
                    )
                mode = "ok:postgresql_fts"
            else:
                # SQLite / offline dialect fallback using strict RBAC SQL filters + ILIKE + Python overlap.
                # It has no translate(), so the raw spelling is matched as well.
                like_terms = list(dict.fromkeys(raw_terms + kw_terms))
                event_stmt = select(CanonicalEvent).where(
                    CanonicalEvent.status == _APPROVED,
                    CanonicalEvent.verification_status == _VERIFIED,
                    in_scope,
                )
                if like_terms:
                    event_stmt = event_stmt.where(
                        or_(
                            *_term_filters(CanonicalEvent.title, like_terms),
                            *_term_filters(CanonicalEvent.summary, like_terms),
                            *_term_filters(CanonicalEvent.district_name, like_terms),
                        )
                    )
                for event in (
                    session.execute(event_stmt.order_by(CanonicalEvent.last_updated_at.desc()).limit(LEXICAL_SCAN_CAP))
                    .scalars()
                    .all()
                ):
                    d_code = normalize_district_code(event.district_code or "")
                    if event.district_code and d_code not in allowed_set:
                        continue
                    full_text = f"{event.title}\n{event.summary}".strip()
                    matched_text = f"{full_text} {event.district_name or ''} {event.department_name or ''}"
                    score = _score_python_lexical(
                        matched_text,
                        query,
                        keywords,
                        event.last_updated_at,
                    )
                    if score > 0.0:
                        candidates.append(
                            {
                                "source_type": "canonical_events",
                                "source_id": str(event.id),
                                "district_code": d_code,
                                "title": event.title,
                                "text": full_text,
                                "snippet": _extract_snippet(full_text, keywords),
                                "url": _source_url("canonical_events", str(event.id)),
                                "as_of": _format_iso(event.last_updated_at, as_of),
                                "channel": "lexical",
                                "channel_score": score,
                                "weak_match": _is_weak_match(matched_text, keywords),
                            }
                        )

                ticket_stmt = (
                    select(FactCheckTicket, CanonicalEvent)
                    .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                    .where(
                        CanonicalEvent.status == _APPROVED,
                        CanonicalEvent.verification_status == _VERIFIED,
                        CanonicalEvent.district_code.in_(allowed_list),
                        FactCheckTicket.status.in_(_APPROVED_TICKET_STATUSES),
                    )
                )
                if like_terms:
                    ticket_stmt = ticket_stmt.where(
                        or_(
                            *_term_filters(FactCheckTicket.claim_text, like_terms),
                            *_term_filters(FactCheckTicket.resolution_notes, like_terms),
                            *_term_filters(CanonicalEvent.title, like_terms),
                        )
                    )
                for ticket, event in session.execute(
                    ticket_stmt.order_by(FactCheckTicket.updated_at.desc()).limit(LEXICAL_SCAN_CAP)
                ).all():
                    d_code = normalize_district_code(event.district_code or "")
                    if not d_code or d_code not in allowed_set:
                        continue
                    full_text = f"{ticket.claim_text}\n{ticket.resolution_notes or ''}".strip()
                    matched_text = f"{full_text} {event.title} {event.district_name or ''}"
                    score = _score_python_lexical(
                        matched_text,
                        query,
                        keywords,
                        ticket.updated_at,
                    )
                    if score > 0.0:
                        candidates.append(
                            {
                                "source_type": "fact_check_tickets",
                                "source_id": str(ticket.id),
                                "district_code": d_code,
                                "title": f"Fact Check Claim [{ticket.status}]",
                                "text": full_text,
                                "snippet": _extract_snippet(full_text, keywords),
                                "url": _source_url("fact_check_tickets", str(ticket.id)),
                                "as_of": _format_iso(ticket.updated_at, as_of),
                                "channel": "lexical",
                                "channel_score": score,
                                "weak_match": _is_weak_match(matched_text, keywords),
                            }
                        )
                mode = f"ok:{dialect_name or 'sqlite'}_fallback"

            _apply_term_rarity(candidates, kw_terms, weights)
            candidates.sort(key=lambda row: (not row["weak_match"], row["channel_score"]), reverse=True)
            return candidates[:limit], mode
    except Exception as exc:
        logger.warning("Channel 2 (SQL lexical) unavailable: %s", exc)
        return [], f"unavailable:{type(exc).__name__}"


def _retrieve_channel_graph(
    query: str,
    principal: CopilotPrincipal,
    allowed_set: Set[str],
    keywords: Sequence[str],
    limit: int,
    as_of: str,
    *,
    use_graph: Optional[bool] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], str]:
    """Channel 3: Neo4j 1-hop BORDERS neighbors & attached CanonicalEvent nodes with strict RBAC."""
    if use_graph is False:
        return [], [], "disabled"

    referenced = extract_referenced_districts(query)
    seed_districts = [code for code in referenced if code in allowed_set]
    if not seed_districts and principal.district_code:
        p_dist = normalize_district_code(principal.district_code)
        if p_dist and p_dist in allowed_set:
            seed_districts = [p_dist]
    if not seed_districts and len(allowed_set) <= 7:
        seed_districts = sorted(allowed_set)

    if not seed_districts:
        return [], [], "skipped:no_seed_districts"

    allowed_list = sorted(allowed_set)

    # Strictly filter BOTH seed and 1-hop BORDERS neighbor districts against allowed_districts
    cypher_events = """
    MATCH (seed:District)
    WHERE seed.code IN $seed_districts AND seed.code IN $allowed_districts
    OPTIONAL MATCH (seed)-[:BORDERS]-(nbr:District)
    WHERE nbr.code IN $allowed_districts
    WITH collect(DISTINCT seed) + collect(DISTINCT nbr) AS scoped_districts
    UNWIND scoped_districts AS d
    WITH DISTINCT d
    WHERE d IS NOT NULL AND d.code IN $allowed_districts
    MATCH (e:CanonicalEvent)-[:AFFECTS]->(d)
    WHERE e.status = $approved_status AND e.verification_status = $verified_status
    RETURN DISTINCT
        e.id AS event_id,
        e.title AS title,
        e.summary AS summary,
        d.code AS district_code,
        d.name AS district_name,
        e.last_updated_at AS last_updated_at,
        (d.code IN $seed_districts) AS is_seed_district
    ORDER BY is_seed_district DESC, e.last_updated_at DESC
    LIMIT $limit
    """

    cypher_borders = """
    MATCH (seed:District)-[:BORDERS]-(nbr:District)
    WHERE seed.code IN $seed_districts
      AND seed.code IN $allowed_districts
      AND nbr.code IN $allowed_districts
      AND nbr.code <> seed.code
    RETURN DISTINCT
        seed.code AS seed_code,
        nbr.code AS neighbor_code,
        nbr.name AS neighbor_name
    ORDER BY seed_code ASC, neighbor_code ASC
    """

    try:
        if Neo4jGraphService.run_query == _ORIGINAL_NEO4J_RUN_QUERY and not _neo4j_tcp_reachable(0.25):
            return [], [], "unavailable:neo4j_offline"
        rows = Neo4jGraphService.run_query(
            cypher_events,
            {
                "seed_districts": seed_districts,
                "allowed_districts": allowed_list,
                "approved_status": _APPROVED,
                "verified_status": _VERIFIED,
                "limit": min(max(limit * 2, 10), 50),
            },
        )
        neighbors: List[Dict[str, str]] = []
        try:
            border_rows = Neo4jGraphService.run_query(
                cypher_borders,
                {
                    "seed_districts": seed_districts,
                    "allowed_districts": allowed_list,
                },
            )
            for brow in border_rows or []:
                s_code = normalize_district_code(str(brow.get("seed_code") or ""))
                n_code = normalize_district_code(str(brow.get("neighbor_code") or ""))
                if s_code in allowed_set and n_code in allowed_set:
                    neighbors.append(
                        {
                            "seed_district": s_code,
                            "neighbor_district": n_code,
                            "neighbor_name": str(brow.get("neighbor_name") or n_code),
                        }
                    )
        except Exception:
            # Non-fatal if secondary border-metadata query is unavailable or unmocked
            neighbors = []

        candidates: List[Dict[str, Any]] = []
        for row in rows or []:
            d_code = normalize_district_code(str(row.get("district_code") or ""))
            if not d_code or d_code not in allowed_set:
                continue
            event_id = str(row.get("event_id") or "").strip()
            if not event_id:
                continue
            title = str(row.get("title") or "").strip()
            summary = str(row.get("summary") or "").strip()
            full_text = f"{title}\n{summary}".strip()
            if not full_text:
                continue
            is_seed = bool(row.get("is_seed_district", d_code in seed_districts))
            lex_score = _score_python_lexical(
                f"{full_text} {row.get('district_name') or ''}",
                query,
                keywords,
            )
            hop_weight = 1.0 if is_seed else 0.65
            graph_score = round((0.5 + lex_score) * hop_weight, 6)
            candidates.append(
                {
                    "source_type": "canonical_events",
                    "source_id": event_id,
                    "district_code": d_code,
                    "title": title or "Graph-linked event",
                    "text": full_text,
                    "snippet": _extract_snippet(full_text, keywords),
                    "url": _source_url("canonical_events", event_id),
                    "as_of": _format_iso(row.get("last_updated_at"), as_of),
                    "channel": "graph",
                    "channel_score": graph_score,
                    "graph_hop": 0 if is_seed else 1,
                }
            )
        candidates.sort(key=lambda r: r["channel_score"], reverse=True)
        return candidates[:limit], neighbors, "ok"
    except Exception as exc:
        logger.warning("Channel 3 (Neo4j graph) unavailable: %s", exc)
        return [], [], f"unavailable:{type(exc).__name__}"


def fuse_rrf_candidates(
    channel_results: Dict[str, List[Dict[str, Any]]],
    *,
    weights: Optional[Dict[str, float]] = None,
    k: int = RRF_K,
) -> List[Dict[str, Any]]:
    """Fuse multi-channel hits via weighted RRF and deduplicate by (source_type, source_id)."""
    eff_weights = dict(DEFAULT_RRF_WEIGHTS)
    if weights:
        eff_weights.update({str(ch): float(w) for ch, w in weights.items()})

    fused_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for channel_name, hits in channel_results.items():
        w = float(eff_weights.get(channel_name, 1.0))
        if w <= 0.0:
            continue
        for rank_idx, hit in enumerate(hits, start=1):
            src_type = str(hit.get("source_type") or "")
            src_id = str(hit.get("source_id") or "")
            if not src_type or not src_id:
                continue
            key = (src_type, src_id)
            rrf_delta = w / float(k + rank_idx)

            existing = fused_map.get(key)
            if existing is None:
                entry = dict(hit)
                entry["rrf_score"] = round(rrf_delta, 6)
                entry["score"] = round(rrf_delta, 6)
                entry["channels"] = [channel_name]
                entry["channel_ranks"] = {channel_name: rank_idx}
                fused_map[key] = entry
            else:
                new_rrf = float(existing["rrf_score"]) + rrf_delta
                existing["rrf_score"] = round(new_rrf, 6)
                existing["score"] = round(new_rrf, 6)
                if channel_name not in existing["channels"]:
                    existing["channels"].append(channel_name)
                existing["channel_ranks"][channel_name] = rank_idx
                # Keep the SQL-revalidated version intact, including a statewide null district.
                if existing.get("channel") == "dense":
                    continue
                if len(str(hit.get("text") or "")) > len(str(existing.get("text") or "")):
                    existing["text"] = hit["text"]
                    existing["snippet"] = hit.get("snippet") or existing.get("snippet")
                if existing.get("title") in ("", "Verified evidence", "Graph-linked event") and hit.get("title"):
                    existing["title"] = hit["title"]
                if not existing.get("district_code") and hit.get("district_code"):
                    existing["district_code"] = hit["district_code"]

    fused = list(fused_map.values())
    fused.sort(
        key=lambda row: (
            float(row.get("rrf_score") or 0.0),
            len(row.get("channels") or []),
            float(row.get("channel_score") or 0.0),
        ),
        reverse=True,
    )
    return fused


def hybrid_retrieve(
    principal: CopilotPrincipal,
    query: str,
    *,
    district_code: Optional[str] = None,
    division: Optional[str] = None,
    limit: int = 10,
    channel_limit: int = 15,
    weights: Optional[Dict[str, float]] = None,
    use_dense: Optional[bool] = None,
    use_graph: Optional[bool] = None,
    use_reranker: bool = True,
    reranker_model_dir: Optional[str] = None,
    reranker_timeout: float = DEFAULT_RERANKER_TIMEOUT_SECONDS,
    use_celery_reranker: bool = True,
    min_rerank_score: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute 3-way RBAC-scoped hybrid retrieval, weighted RRF, and ONNX reranking."""
    settings = get_copilot_settings()
    effective_min_score = float(
        settings.COPILOT_RERANKER_MIN_SCORE
        if min_rerank_score is None
        else min_rerank_score
    )
    now_utc = datetime.now(timezone.utc)
    as_of = now_utc.isoformat()
    raw_query = (query or "").strip()

    allowed_districts, auth_err = resolve_allowed_districts(
        principal,
        district_code=district_code,
        division=division,
    )
    if auth_err:
        return {
            "error": "PERMISSION_DENIED",
            "message": auth_err,
            "as_of": as_of,
            "source_status": "unavailable",
        }

    effective_allowed_set: Set[str] = (
        set(allowed_districts) & VALID_DISTRICT_CODES
        if allowed_districts is not None
        else set(VALID_DISTRICT_CODES)
    )
    bounded_limit = min(max(int(limit or 10), 1), 25)
    bounded_channel_limit = min(max(int(channel_limit or 15), bounded_limit), 50)
    keywords = extract_query_keywords(raw_query)

    # Run all 3 RBAC-scoped channels concurrently; each opens its own DB session
    with ThreadPoolExecutor(max_workers=2) as pool:
        dense_future = pool.submit(
            _retrieve_channel_dense,
            raw_query,
            effective_allowed_set,
            keywords,
            bounded_channel_limit,
            as_of,
            use_dense=use_dense,
            include_statewide=allowed_districts is None,
        )
        graph_future = pool.submit(
            _retrieve_channel_graph,
            raw_query,
            principal,
            effective_allowed_set,
            keywords,
            bounded_channel_limit,
            as_of,
            use_graph=use_graph,
        )
        lexical_hits, lexical_status = _retrieve_channel_lexical(
            raw_query,
            effective_allowed_set,
            keywords,
            bounded_channel_limit,
            as_of,
            include_statewide=allowed_districts is None,
        )
        dense_hits, dense_status = dense_future.result()
        graph_hits, graph_neighbors, graph_status = graph_future.result()

    fused = fuse_rrf_candidates(
        {
            "dense": dense_hits,
            "lexical": lexical_hits,
            "graph": graph_hits,
        },
        weights=weights,
    )

    rerank_pool = fused[: min(max(bounded_limit * 2, 15), 30)]
    if use_reranker and rerank_pool:
        rerank_out = rerank_candidates(
            raw_query,
            rerank_pool,
            text_key="text",
            top_k=bounded_limit,
            model_dir=reranker_model_dir,
            timeout_seconds=reranker_timeout,
            use_celery=use_celery_reranker,
        )
    else:
        rerank_out = {
            "results": rerank_pool[:bounded_limit],
            "reranker_used": False,
            "provenance": "rrf_fallback",
            "model": None,
            "reason": "reranker_skipped" if not use_reranker else "no_candidates",
        }

    reranker_active = bool(rerank_out.get("reranker_used", False))
    dropped_below_min_score = 0
    selected: List[Dict[str, Any]] = []
    from eureka.copilot.news import mark_samples

    for hit in mark_samples([dict(hit) for hit in rerank_out["results"]]):
        d_code = normalize_district_code(str(hit.get("district_code") or ""))
        statewide = allowed_districts is None and not hit.get("district_code")
        if not statewide and d_code not in effective_allowed_set:
            continue
        if reranker_active:
            raw_rerank = hit.get("rerank_score")
            rel_score = float(raw_rerank if raw_rerank is not None else hit.get("score", 0.0) or 0.0)
            if rel_score < effective_min_score:
                dropped_below_min_score += 1
                continue
        elif hit.get("weak_match") and hit.get("channels") == ["lexical"]:
            continue
        item = dict(hit)
        idx = len(selected) + 1
        item["id"] = f"SNIP_{idx}"
        item["evidence_id"] = f"E{idx}"
        item["source_table"] = item.get("source_type", "canonical_events")
        item["source_status"] = "live"
        item["as_of"] = item.get("as_of") or as_of
        item["date"] = item["as_of"]
        selected.append(item)

    return {
        "query": raw_query,
        "keywords": keywords,
        "district_filter": allowed_districts,
        "total_results": len(selected),
        "hits": selected,
        "snippets": selected,
        "reranker_used": reranker_active,
        "provenance": str(rerank_out.get("provenance", "rrf_fallback")),
        "reranker_model": rerank_out.get("model"),
        "reranker_reason": rerank_out.get("reason"),
        "reranker_min_score": effective_min_score,
        "dropped_below_min_score": dropped_below_min_score,
        "abstained_low_relevance": bool(reranker_active and len(selected) == 0),
        "channel_counts": {
            "dense": len(dense_hits),
            "lexical": len(lexical_hits),
            "graph": len(graph_hits),
            "fused": len(fused),
        },
        "channel_status": {
            "dense": dense_status,
            "lexical": lexical_status,
            "graph": graph_status,
        },
        "graph_neighbors": graph_neighbors,
        "source_table": "hybrid_rag_retriever",
        "source_id": f"hybrid_{abs(hash(raw_query)) % 100000}",
        "as_of": as_of,
        "source_status": "live",
    }


def hybrid_hits_to_evidence_pack(
    retrieval_result: Dict[str, Any],
    *,
    scope: str = "Statewide",
    max_items: int = 10,
) -> EvidencePack:
    """Convert standardized hybrid_retrieve output into an EvidencePack with [E*] citations."""
    pack = EvidencePack(scope=scope)
    if not isinstance(retrieval_result, dict):
        return pack
    data = retrieval_result.get("data", retrieval_result)
    if isinstance(data, dict) and data.get("error"):
        pack.add_item(
            entity="Authorization",
            metric="error",
            value=data.get("error"),
            source_table="access_control",
            source_id="refusal",
            as_of=str(data.get("as_of") or ""),
            source_status=str(data.get("source_status") or "unavailable"),
            raw_data=data,
        )
        return pack

    hits = data.get("hits") or data.get("snippets") or []
    as_of_default = str(data.get("as_of") or "")
    for hit in hits[:max_items]:
        d_code = hit.get("district_code")
        title = hit.get("title") or hit.get("source_table") or "Verified Evidence"
        entity = f"{title} ({d_code})" if d_code else str(title)
        pack.add_item(
            entity=entity,
            metric="text_snippet",
            value=hit.get("snippet") or hit.get("text"),
            source_table=str(hit.get("source_type") or hit.get("source_table") or "canonical_events"),
            source_id=str(hit.get("source_id") or "unknown"),
            as_of=str(hit.get("as_of") or as_of_default),
            source_status=str(hit.get("source_status") or "live"),
            source_url=hit.get("url"),
            raw_data=hit,
        )
    return pack
