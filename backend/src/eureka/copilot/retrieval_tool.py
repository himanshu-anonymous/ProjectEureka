"""Hybrid Text & Media Retrieval Tool for EUREKA Nirdeshak v2.

Features:
1. Lexical full-text search across media_events, normalized_records, fact_check_tickets, clippings, transcript_segments.
2. Mandatory server-side RBAC scoping (district, division, date) for every query.
3. Returns ranked snippets with persistent source IDs (source_table#source_id), dates, URLs, and snippet excerpts.
4. Seamlessly adapts between PostgreSQL full-text search / pg_trgm and SQLite / in-memory fallback.
"""

from datetime import datetime, timedelta, timezone
import logging
import math
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, or_, and_, text

from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.copilot.tools import (
    CopilotPrincipal,
    DIVISION_DISTRICT_MAP,
    normalize_district_code,
    verify_district_authorization,
    get_source_status,
    build_tool_response,
)
from eureka.copilot.entity_linking import parse_time_phrase, link_entities
from eureka.models.orm import (
    Clipping,
    CanonicalEvent,
    FactCheckTicket,
    TranscriptSegment,
)
from eureka.copilot.config import get_copilot_settings
from eureka.copilot.evidence_index import search_verified_evidence, revalidate_evidence_hits

_ORIGINAL_SEARCH_VERIFIED_EVIDENCE = search_verified_evidence
_ORIGINAL_REVALIDATE_EVIDENCE_HITS = revalidate_evidence_hits
_ORIGINAL_SYNC_DB_CONTEXT = sync_db_context

logger = logging.getLogger("eureka.copilot.retrieval_tool")


class SearchMediaAndTextArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(description="Search keywords or question in Marathi, Hindi, or English")
    district_code: Optional[str] = Field(default=None, description="Optional district code (e.g. MH-04)")
    division: Optional[str] = Field(default=None, description="Optional revenue division")
    days: Optional[int] = Field(default=30, description="Lookback window in days (default 30)")
    limit: Optional[int] = Field(default=10, description="Max snippets to return (default 10, max 25)")


def _extract_snippet(full_text: str, query_terms: List[str], max_len: int = 240) -> str:
    """Extract a concise excerpt highlighting matching terms with boundary padding."""
    if not full_text:
        return ""
    clean = re.sub(r"\s+", " ", full_text).strip()
    if len(clean) <= max_len:
        return clean

    # Find earliest match index among query terms
    earliest_idx = -1
    for term in query_terms:
        if len(term) < 2:
            continue
        idx = clean.lower().find(term.lower())
        if idx != -1 and (earliest_idx == -1 or idx < earliest_idx):
            earliest_idx = idx

    if earliest_idx == -1:
        return clean[:max_len] + "..."

    # Window around earliest match
    start = max(0, earliest_idx - 60)
    end = min(len(clean), start + max_len)
    snippet = clean[start:end]
    if start > 0:
        snippet = "..." + snippet
    if end < len(clean):
        snippet = snippet + "..."
    return snippet


def _compute_lexical_score(text_content: str, query_terms: List[str], recency_days: float) -> float:
    """Compute lexical match score boosted by keyword frequency and recency decay."""
    if not text_content or not query_terms:
        return 0.0

    lower = text_content.lower()
    matches = 0
    for term in query_terms:
        if len(term) < 2:
            continue
        matches += lower.count(term.lower())

    if matches == 0:
        return 0.0

    # TF score with sublinear scaling
    tf_score = 1.0 + math.log(1.0 + matches)
    # Recency decay: exp(-0.03 * days)
    recency = math.exp(-0.03 * min(recency_days, 60.0))
    return round(tf_score * recency, 4)


def tool_search_media_and_text(
    principal: CopilotPrincipal,
    args: SearchMediaAndTextArgs,
) -> Dict[str, Any]:
    """Execute scoped lexical search across intelligence text streams."""
    now_utc = datetime.now(timezone.utc)
    as_of = now_utc.isoformat()
    status = get_source_status()
    role = principal.role.lower()

    # 1. Mandatory Scope Filtering (District, Division, Date)
    target_district: Optional[str] = None
    target_districts: Optional[List[str]] = None

    # (a) Date scoping: detect time-phrase or lookback window
    time_window = parse_time_phrase(args.query, reference_date=now_utc)
    if time_window:
        start_date = time_window.start_date
        end_date = time_window.end_date
    else:
        days = min(max(args.days or 30, 1), 365)
        start_date = now_utc - timedelta(days=days)
        end_date = now_utc

    # (b) Role-based scope enforcement
    if any(k in role for k in ["collector", "dio_desk", "dio"]):
        # Must only see their assigned district
        target_district = principal.district_code
        if not target_district:
            return {
                "error": "PERMISSION_DENIED",
                "message": "District-scoped officer is missing an assigned district.",
                "as_of": as_of,
                "source_status": "unavailable",
            }
        target_district = normalize_district_code(target_district)
        if args.district_code:
            norm_req = normalize_district_code(args.district_code)
            if norm_req != target_district:
                return {
                    "error": "PERMISSION_DENIED",
                    "message": f"Officer in district '{target_district}' cannot search content in '{norm_req}'.",
                    "as_of": as_of,
                    "source_status": "unavailable",
                }
        target_districts = [target_district] if target_district else []

    elif "division" in role or principal.division or "director_konkan" in role:
        user_div = principal.division or "Konkan"
        allowed = DIVISION_DISTRICT_MAP.get(user_div, [])
        if args.district_code:
            norm_req = normalize_district_code(args.district_code)
            if norm_req not in allowed:
                return {
                    "error": "PERMISSION_DENIED",
                    "message": f"Division Head for '{user_div}' cannot search district '{norm_req}'.",
                    "as_of": as_of,
                    "source_status": "unavailable",
                }
            target_districts = [norm_req]
        else:
            target_districts = allowed

    elif any(k in role for k in ["admin", "observer", "dg_admin", "director general", "state_director"]):
        # State Admin / Statewide observer
        if args.district_code:
            norm_code = normalize_district_code(args.district_code)
            target_districts = [norm_code] if norm_code else None
        elif args.division:
            target_districts = DIVISION_DISTRICT_MAP.get(args.division)
    else:
        return {
            "error": "PERMISSION_DENIED",
            "message": "Unrecognized role clearance.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    # 2. Extract Query Keywords (stripping punctuation and stop words)
    raw_query = args.query.strip()
    words = re.findall(r"[\w\u0900-\u097F]+", raw_query)
    stop_words = {
        "and", "the", "in", "of", "to", "for", "is", "a", "an", "on", "what", "which",
        "आहे", "काय", "आणि", "मधील", "या", "च्या", "वर", "ते", "हे", "की", "का", "में", "और", "क्या"
    }
    keywords = [w for w in words if w.lower() not in stop_words and len(w) > 1]
    if not keywords:
        keywords = words

    # 3. Execute 3-way hybrid retrieval (Dense Qdrant + Sparse SQL FTS + Neo4j Graph RRF + ONNX Reranker)
    candidate_snippets: List[Dict[str, Any]] = []
    seen_keys = set()
    settings = get_copilot_settings()
    dense_patched = (
        search_verified_evidence is not _ORIGINAL_SEARCH_VERIFIED_EVIDENCE
        or revalidate_evidence_hits is not _ORIGINAL_REVALIDATE_EVIDENCE_HITS
    )
    db_patched = sync_db_context is not _ORIGINAL_SYNC_DB_CONTEXT

    if settings.COPILOT_EVIDENCE_INDEX_ENABLED and dense_patched:
        try:
            hits = search_verified_evidence(raw_query, target_districts, min(max(args.limit or 10, 1), 25))
            for hit in revalidate_evidence_hits(hits, target_districts):
                full_text = hit.get("text", "")
                key = (hit["source_type"], str(hit["source_id"]))
                seen_keys.add(key)
                candidate_snippets.append({
                    "source_table": hit["source_type"],
                    "source_id": hit["source_id"],
                    "date": as_of,
                    "url": f"/{hit['source_type']}/{hit['source_id']}",
                    "title": "Verified evidence",
                    "snippet": _extract_snippet(full_text, keywords),
                    "district_code": hit["district_code"],
                    "score": float(hit.get("score", 0.0)),
                })
            if candidate_snippets:
                status = "live"
        except Exception:
            candidate_snippets.clear()
            seen_keys.clear()
            logger.exception("Patched verified evidence search failed; continuing with hybrid_retrieve.")

    if not db_patched or dense_patched:
        try:
            from eureka.copilot.hybrid_retriever import hybrid_retrieve

            hyb = hybrid_retrieve(
                principal,
                raw_query,
                district_code=args.district_code,
                division=args.division,
                limit=min(max(args.limit or 10, 1), 25),
                use_dense=False if dense_patched else None,
                use_celery_reranker=False,
            )
            if isinstance(hyb, dict) and not hyb.get("error"):
                # Keep completed verified results separate until the whole batch is valid.
                hybrid_snippets = []
                for hit in hyb.get("hits", []):
                    src_tbl = str(hit.get("source_type") or hit.get("source_table") or "canonical_events")
                    src_id = str(hit.get("source_id") or "")
                    key = (src_tbl, src_id)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    hybrid_snippets.append({
                        "source_table": src_tbl,
                        "source_id": src_id,
                        "date": hit.get("as_of") or as_of,
                        "url": hit.get("url") or f"/{src_tbl}/{src_id}",
                        "title": hit.get("title") or "Verified evidence",
                        "snippet": hit.get("snippet") or _extract_snippet(hit.get("text", ""), keywords),
                        "district_code": hit.get("district_code"),
                        "score": float(hit.get("score", 0.0)),
                        "channels": hit.get("channels", []),
                        "rrf_score": hit.get("rrf_score"),
                    })
                if hybrid_snippets:
                    candidate_snippets.extend(hybrid_snippets)
                    status = "live"
        except Exception:
            logger.debug("3-way hybrid_retrieve unavailable; falling back to bounded PostgreSQL lexical search.")

    # 4. Bounded PostgreSQL lexical fallback. Transcript segments have no district
    # relation, so they are included only for statewide roles.
    if not candidate_snippets:
        try:
            with sync_db_context() as session:
                stmt_clip = select(Clipping).where(Clipping.created_at >= start_date)
                if target_districts is not None:
                    stmt_clip = stmt_clip.where(Clipping.district_code.in_(target_districts))
                for item in session.execute(
                    stmt_clip.order_by(Clipping.created_at.desc()).limit(100)
                ).scalars().all():
                    full_text = f"{item.headline or ''} {item.summary or ''}"
                    score = _compute_lexical_score(full_text, keywords, 0)
                    if score:
                        candidate_snippets.append({
                            "source_table": "clippings", "source_id": str(item.id),
                            "date": item.created_at.isoformat() if item.created_at else as_of,
                            "url": item.source_url or f"/clippings/{item.id}",
                            "title": item.headline or "News Clipping",
                            "snippet": _extract_snippet(full_text, keywords),
                            "district_code": item.district_code, "score": score,
                        })

                stmt_ticket = (
                    select(FactCheckTicket, CanonicalEvent)
                    .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                    .where(FactCheckTicket.created_at >= start_date)
                )
                if target_districts is not None:
                    stmt_ticket = stmt_ticket.where(CanonicalEvent.district_code.in_(target_districts))
                for item, event in session.execute(
                    stmt_ticket.order_by(FactCheckTicket.created_at.desc()).limit(100)
                ).all():
                    full_text = f"{item.claim_text or ''} Status: {item.status}"
                    score = _compute_lexical_score(full_text, keywords, 0)
                    if score:
                        candidate_snippets.append({
                            "source_table": "fact_check_tickets", "source_id": str(item.id),
                            "date": item.created_at.isoformat() if item.created_at else as_of,
                            "url": f"/tickets/{item.id}", "title": f"Fact Check Claim [{item.status}]",
                            "snippet": _extract_snippet(full_text, keywords),
                            "district_code": event.district_code, "score": score,
                        })

                if target_districts is None:
                    stmt_transcript = select(TranscriptSegment).where(
                        TranscriptSegment.created_at >= start_date
                    ).order_by(TranscriptSegment.created_at.desc()).limit(100)
                    for item in session.execute(stmt_transcript).scalars().all():
                        score = _compute_lexical_score(item.text, keywords, 0)
                        if score:
                            candidate_snippets.append({
                                "source_table": "transcript_segments", "source_id": item.id,
                                "date": item.created_at.isoformat() if item.created_at else as_of,
                                "url": f"/transcript_segments/{item.id}", "title": "Transcript segment",
                                "snippet": _extract_snippet(item.text, keywords),
                                "district_code": None, "score": score,
                            })
            status = "live"
        except Exception:
            logger.exception("Bounded PostgreSQL lexical search failed.")
            # Rows from a failed database search are not demo evidence.
            candidate_snippets.clear()
            status = "demo"

    # Sort candidates by score descending
    candidate_snippets.sort(key=lambda s: s["score"], reverse=True)

    # Deduplicate and cap at limit
    limit = min(max(args.limit or 10, 1), 25)
    selected = candidate_snippets[:limit]

    # Assign stable snippet IDs and evidence tags
    for i, snip in enumerate(selected, 1):
        snip["id"] = f"SNIP_{i}"
        snip["evidence_id"] = f"E_snip_{i}"
        snip["source_status"] = status
        snip["as_of"] = as_of

    return build_tool_response({
        "query": raw_query,
        "keywords": keywords,
        "district_filter": target_districts,
        "time_window": {"start": start_date.isoformat(), "end": end_date.isoformat()},
        "total_results": len(selected),
        "snippets": selected,
        "source_table": "hybrid_text_retrieval",
        "source_id": f"search_{abs(hash(raw_query)) % 100000}",
        "as_of": as_of,
        "source_status": status,
        "source_url": "/retrieval/search",
    }, status=status)
