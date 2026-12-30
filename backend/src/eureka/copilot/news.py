"""Collected news: headlines for news questions, and their tone for sentiment questions.

News nobody has verified is shown to state administrators only, and always marked. Other officers see verified news.
"""

import logging
import re
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from eureka.copilot.hybrid_retriever import fold, resolve_allowed_districts
from eureka.copilot.records import (
    _IN_MARATHI, _RECORD_WORDS, _SCORE_WORDS, NOT_FILED, TOWNS, RecordsOverviewArgs, _local_day, _midnight, _today, args_for_question,
    known_topics, names_outside_place, parse_period, tool_records_overview, topic_terms, word_root,
)
from eureka.copilot.tools import COPILOT_TOOLS_MAP, CopilotPrincipal, extract_districts_from_query
from eureka.core.database import sync_db_context
from eureka.core.reference_data import CODE_OF_PLACE, stored_places
from eureka.models.enums import CanonicalEventStatus, UserRole, VerificationStatus
from eureka.models.orm import NOT_NEWS, CanonicalEvent, EventSourceLink, NormalizedRecord, RawEvent

logger = logging.getLogger("eureka.copilot.news")

RECENT_DAYS = 30
LISTED = 8
REASONS = 5
TONES = ("negative", "neutral", "positive")
# Weaker tags were wrong too often on a sample of 90 real headlines.
MIN_TONE_STRENGTH = 0.5
# This agency's stories all carry a Mumbai dateline, whatever they are about.
MUMBAI_DATELINE = "PIB Mumbai"
_NAMES_MUMBAI = re.compile(r"mumbai|मुंबई", re.IGNORECASE)

_TONE_WORDS = re.compile(r"\b(?:(?:public|people'?s?) )?(?:sentiments?|mood|tone|opinion)\b|(?:लोगों|लोकांच\S*|जनता|जनतेच\S*)\s+(?:का|की|के)?\s*(?=मूड|भावना)|भावना|भावनि\S*|जनभावना|जनमत|मूड")
_PEOPLE = re.compile(r"\b(?:people|public|citizens?|residents)(?:'?s)?\b")
_FEELING_WORDS = re.compile(r"\b(?:people|public|citizens?|residents)\b.*\b(?:feel\w*|angry|anger|upset|unhappy|happy|satisfied)\b|\b(?:angry|upset|unhappy|happy)\b.*\b(?:people|public|citizens?|residents)\b")
_RANKING_WORDS = re.compile(
    r"\b(?:scores?|rank(?:ing|ed)?|pillars?|index|leaderboard|compare|versus|vs|which districts?|by district|all districts|division)\b"
    r"|निर्देशांक|क्रमवारी|तुलना|गुणांक|स्कोर|रँकिंग|विभाग"
)

_VERIFIED_WORDS = re.compile(r"\b(?:(?:un)?(?:verified|confirmed)|verification)\b|पडताळ|सत्यापित")
_SHARE_WORDS = re.compile(r"\b(?:percent(?:age)?|proportion|ratio|rate|share|how much|how many|number of)\b|%|टक्के|प्रमाण|प्रतिशत|किती|कितन")
# "percentage verified" can only mean news, unless it names something else that is counted.
_PERCENT_WORDS = re.compile(r"\b(?:percent(?:age)?|proportion|ratio|rate|share)\b|%|टक्के|प्रमाण|प्रतिशत")
_OTHER_COUNTS = re.compile(r"\b(?:rumou?rs?|tickets?|complaints?|grievances?|claims?|schemes?)\b|अफ़?वा|तक्रार|शिकायत|योजना")
_EFFECT_WORDS = re.compile(r"\b(?:affect\w*|impact\w*|effects?)\b|परिणाम|प्रभाव|असर")


class VerifiedShareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_codes: List[str] = Field(default_factory=list, max_length=36, description="Districts to include, e.g. MH-09")
    start: Optional[date] = Field(default=None, description="First day, Indian time")
    end: Optional[date] = Field(default=None, description="Last day, Indian time")


class SentimentOverviewArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", description="Topic words to find in the headlines")
    district_codes: List[str] = Field(default_factory=list, max_length=36, description="Districts to include, e.g. MH-03")
    start: Optional[date] = Field(default=None, description="First day, Indian time")
    end: Optional[date] = Field(default=None, description="Last day, Indian time")
    view: str = Field(default="auto", description="Chart the officer asked for")


def asks_for_tone(query: str) -> bool:
    lowered = query.lower()
    return bool(_TONE_WORDS.search(lowered) or _FEELING_WORDS.search(lowered)) and not _RANKING_WORDS.search(lowered)


def _collected() -> Any:
    """Events that came from a news source. Sample events carry no collection mark."""
    return (
        select(CanonicalEvent, RawEvent.raw_metadata)
        .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(RawEvent.raw_metadata["ingested_via"].as_string().is_not(None), EventSourceLink.bound_by.not_in(NOT_NEWS))
    )


def _read_news(
    session: Any, principal: CopilotPrincipal, codes: Optional[Sequence[str]], topics: str, start: date, end: date,
    repeats: bool = False,
) -> List[Dict[str, Any]]:
    verified = (
        (CanonicalEvent.verification_status == VerificationStatus.VERIFIED.value)
        & (CanonicalEvent.status == CanonicalEventStatus.APPROVED.value)
    )
    waiting = (
        (CanonicalEvent.verification_status == VerificationStatus.UNVERIFIED.value)
        & (CanonicalEvent.status == CanonicalEventStatus.PENDING_REVIEW.value)
    )
    stmt = _collected().where(
        or_(verified, waiting) if principal.role == UserRole.DG_STATE_ADMIN else verified,
        CanonicalEvent.first_detected_at >= _midnight(start), CanonicalEvent.first_detected_at < _midnight(end + timedelta(days=1)),
    )
    if codes is not None:
        stmt = stmt.where(CanonicalEvent.district_code.in_(stored_places(codes)))
    for term in topics.split():
        words = {term, word_root(fold(term)), word_root(fold(_IN_MARATHI.get(term.lower(), term)))}
        stmt = stmt.where(or_(*(
            column.icontains(word, autoescape=True) for word in words for column in (CanonicalEvent.title, CanonicalEvent.summary)
        )))
    found: Dict[Any, Dict[str, Any]] = {}
    for event, metadata in session.execute(stmt.order_by(CanonicalEvent.first_detected_at.desc(), CanonicalEvent.id)):
        code = CODE_OF_PLACE.get(event.district_code)
        if code == "MH-01" and metadata.get("outlet") == MUMBAI_DATELINE and not _NAMES_MUMBAI.search(event.title):
            code = None
            if codes is not None:
                continue
        strength = abs(event.sentiment_score or 0.0)
        tone = (event.sentiment_label or "").lower()
        found.setdefault(event.id, {
            "source_type": "canonical_events", "source_id": str(event.id), "title": event.title,
            "date": _local_day(event.first_detected_at).isoformat(), "district_code": code,
            "source_url": metadata.get("url"), "outlet": metadata.get("outlet"), "tone": "neutral" if tone and strength < MIN_TONE_STRENGTH else tone, "strength": strength,
            "verified": event.verification_status == VerificationStatus.VERIFIED.value,
        })
    if repeats:
        return list(found.values())
    # Outlets repeat a headline under several addresses.
    return list({item["title"].strip(): item for item in reversed(found.values())}.values())[::-1]


def _scope(principal: CopilotPrincipal, requested: Sequence[str]) -> Tuple[Optional[List[str]], Optional[str]]:
    allowed, denied = resolve_allowed_districts(principal)
    for code in requested:
        denied = denied or resolve_allowed_districts(principal, district_code=code)[1]
    return list(requested) or allowed, denied


def latest_news(principal: CopilotPrincipal, codes: Sequence[str], topics: str, start: Optional[date], end: Optional[date]) -> List[Dict[str, Any]]:
    """The newest collected headlines this officer may see, or none when they cannot be read."""
    scope, denied = _scope(principal, codes)
    if denied:
        return []
    end = end or _today()
    try:
        with sync_db_context() as session:
            return _read_news(session, principal, scope, topics, start or end - timedelta(days=RECENT_DAYS - 1), end)[:LISTED]
    except Exception as exc:
        logger.warning("Collected news could not be read: %s", type(exc).__name__)
        return []


def recent_news(principal: CopilotPrincipal, start: date, end: date, *, repeats: bool = False) -> Optional[List[Dict[str, Any]]]:
    """Every collected headline this officer may see in a period, newest first. None when they cannot be read.

    ``repeats`` keeps every copy of a headline, for callers that split the period and remove them themselves.
    """
    scope, denied = _scope(principal, [])
    if denied:
        return []
    try:
        with sync_db_context() as session:
            return _read_news(session, principal, scope, "", start, end, repeats)
    except Exception as exc:
        logger.warning("Collected news could not be read: %s", type(exc).__name__)
        return None


def tool_sentiment_overview(principal: CopilotPrincipal, args: SentimentOverviewArgs) -> Dict[str, Any]:
    """Count collected headlines by tone and list the ones behind it."""
    as_of = datetime.now(timezone.utc).isoformat()
    requested = list(dict.fromkeys(code.upper() for code in args.district_codes))
    codes, denied = _scope(principal, requested)
    if denied:
        return {"error": "PERMISSION_DENIED", "message": denied, "as_of": as_of, "source_status": "live"}
    end = args.end or _today()
    start = args.start or end - timedelta(days=RECENT_DAYS - 1)
    try:
        with sync_db_context() as session:
            items = _read_news(session, principal, codes, args.query, start, end)
            loaded = bool(items) or session.execute(_collected().limit(1)).first() is not None
    except Exception as exc:
        logger.warning("Collected news could not be read: %s", type(exc).__name__)
        return {
            "error": "DATA_UNAVAILABLE", "message": "Collected news is currently unavailable.", "as_of": as_of, "source_status": "unavailable",
        }
    items = [item for item in items if item["tone"] in TONES]
    by_day = Counter((item["date"], item["tone"]) for item in items)
    days = [(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]
    counts = {tone: sum(item["tone"] == tone for item in items) for tone in TONES}
    return {
        "data": {
            "district_codes": requested, "area": list(codes) if codes is not None else [], "topic": args.query,
            "start": start.isoformat(), "end": end.isoformat(), "total": len(items), "loaded": loaded, "counts": counts,
            "unverified": sum(not item["verified"] for item in items),
            "by_day": [{"day": day, **{tone: by_day[(day, tone)] for tone in TONES}} for day in days if any(by_day[(day, tone)] for tone in TONES)],
            "hits": [
                item for tone in TONES
                for item in sorted((i for i in items if i["tone"] == tone), key=lambda i: (i["strength"], i["date"]), reverse=True)[:REASONS]
            ],
        },
        "view": args.view, "as_of": as_of, "source_status": "live",
    }


def tone_for_question(
    query: str, principal: CopilotPrincipal, free_wording: bool = False,
) -> Optional[Tuple[SentimentOverviewArgs, Dict[str, Any]]]:
    """The answer to a sentiment question, or None when no news was ever collected and another tool should try."""
    from eureka.copilot.intent_router import detect_chart_view, normalize_numerals
    from eureka.copilot.policy_guardrail import drop_out_of_scope_excerpts

    query = normalize_numerals(query)
    start, end = parse_period(query)
    terms = topic_terms(_SCORE_WORDS.sub(" ", _TONE_WORDS.sub(" ", _FEELING_WORDS.sub(" ", _PEOPLE.sub(" ", query.lower())))))
    args = SentimentOverviewArgs(
        query=" ".join(known_topics(terms) if free_wording else terms),
        district_codes=extract_districts_from_query(query, principal), start=start, end=end, view=detect_chart_view(query),
    )
    result = tool_sentiment_overview(principal, args)
    if result.get("error") == "DATA_UNAVAILABLE" or ("error" not in result and not result["data"]["loaded"]):
        return None
    from eureka.copilot.records_view import FEW_HEADLINES

    # A town, or a word that is no known subject, must not hide the mood of the district that was asked about.
    subjects = [term for term in known_topics(args.query.split()) if term not in TOWNS and term not in TOWNS.values()]
    if "error" not in result and result["data"]["total"] < FEW_HEADLINES and args.district_codes and args.query and not subjects:
        whole = tool_sentiment_overview(principal, args.model_copy(update={"query": ""}))
        found = (whole.get("data") or {}).get("total", 0)
        if found and not result["data"]["total"]:
            whole["data"]["unmatched"], args.query, result = args.query, "", whole
        elif found > result["data"]["total"]:
            result["data"]["whole"] = {"total": found, "counts": whole["data"]["counts"]}
    if "error" not in result and not result["data"]["total"]:
        releases = args_for_question(query, principal)
        releases.query, releases.group, releases.view = args.query, "time", "auto"
        found = tool_records_overview(principal, releases)
        if (found.get("data") or {}).get("total"):
            result["records"] = {**drop_out_of_scope_excerpts(found, principal), "list_only": True}
    return args, drop_out_of_scope_excerpts(result, principal)


def asks_for_a_share(query: str) -> bool:
    return bool(_SHARE_WORDS.search(query.lower()))


def asks_for_verified_share(query: str) -> bool:
    lowered = query.lower()
    if not (_VERIFIED_WORDS.search(lowered) and _SHARE_WORDS.search(lowered)):
        return False
    return bool(_RECORD_WORDS.search(lowered) or (_PERCENT_WORDS.search(lowered) and not _OTHER_COUNTS.search(lowered)))


def tool_verified_share(principal: CopilotPrincipal, args: VerifiedShareArgs) -> Dict[str, Any]:
    """Count verified and unverified headlines, and the official releases, for a place and period."""
    as_of = datetime.now(timezone.utc).isoformat()
    end = args.end or _today()
    start = args.start or end - timedelta(days=RECENT_DAYS - 1)
    releases = tool_records_overview(principal, RecordsOverviewArgs(district_codes=args.district_codes, start=start, end=end))
    if "error" in releases:
        return releases
    codes, _denied = _scope(principal, releases["data"]["district_codes"])
    try:
        with sync_db_context() as session:
            items = _read_news(session, principal, codes, "", start, end)
    except Exception as exc:
        logger.warning("Collected news could not be read: %s", type(exc).__name__)
        return {
            "error": "DATA_UNAVAILABLE", "message": "Collected news is currently unavailable.", "as_of": as_of, "source_status": "unavailable",
        }
    verified = sum(item["verified"] for item in items)
    sees_all = principal.role == UserRole.DG_STATE_ADMIN
    return {
        "data": {
            "district_codes": releases["data"]["district_codes"], "area": list(codes) if codes is not None else [],
            "start": start.isoformat(), "end": end.isoformat(), "releases": releases["data"]["total"], "headlines": len(items), "verified": verified,
            "percent": round(100 * verified / len(items)) if sees_all and items else None, "sees_all": sees_all,
            "not_filed": bool(NOT_FILED.intersection(releases["data"]["district_codes"])),
        },
        "as_of": as_of, "source_status": "live",
    }


def verified_share_for_question(query: str, principal: CopilotPrincipal) -> Optional[Tuple[VerifiedShareArgs, Dict[str, Any]]]:
    from eureka.copilot.intent_router import normalize_numerals

    query = normalize_numerals(query)
    start, end = parse_period(query)
    args = VerifiedShareArgs(district_codes=extract_districts_from_query(query, principal), start=start, end=end)
    result = tool_verified_share(principal, args)
    return None if result.get("error") == "DATA_UNAVAILABLE" else (args, result)


def outside_event_for_question(query: str, principal: CopilotPrincipal) -> Optional[Tuple[RecordsOverviewArgs, Dict[str, Any]]]:
    """Recent records on an event outside the state, or None when nothing names both the event and the place."""
    from eureka.copilot.intent_router import normalize_numerals
    from eureka.copilot.records import records_for_question

    query = normalize_numerals(query)
    terms = known_topics(topic_terms(query))
    if len(terms) < 2 or not names_outside_place(terms):
        return None
    if parse_period(query) == (None, None):
        query = f"{query} last {RECENT_DAYS} days"
    found = records_for_question(query, principal, free_wording=True)
    if found and "error" not in found[1]:
        found[1]["asked_effect"] = bool(_EFFECT_WORDS.search(query.lower()))
    return found


def mark_samples(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Mark events that came from no source, and put them after real ones."""
    ids = {}
    for hit in hits:
        try:
            ids[uuid.UUID(str(hit.get("source_id")))] = hit
        except ValueError:
            continue
    if not ids:
        return hits
    try:
        with sync_db_context() as session:
            events = set(session.scalars(select(CanonicalEvent.id).where(CanonicalEvent.id.in_(ids))))
            collected = set(session.scalars(
                select(EventSourceLink.canonical_event_id)
                .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
                .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
                .where(EventSourceLink.canonical_event_id.in_(events), RawEvent.raw_metadata["ingested_via"].as_string().is_not(None))
            ))
    except Exception as exc:
        logger.warning("Sample events could not be marked: %s", type(exc).__name__)
        return hits
    samples = {str(event_id) for event_id in events - collected}
    for hit in hits:
        hit["sample"] = str(hit.get("source_id")) in samples
    return sorted(hits, key=lambda hit: hit["sample"])


COPILOT_TOOLS_MAP["verified_share"] = (VerifiedShareArgs, tool_verified_share)
COPILOT_TOOLS_MAP["sentiment_overview"] = (SentimentOverviewArgs, tool_sentiment_overview)
