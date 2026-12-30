"""Governed Read-Only Domain Tools for Open UI Copilot.

MANDATORY CONSTRAINTS:
1. Purely read-only tools: No SQL or Cypher generation from the model.
2. Injects Principal scope server-side: DIO/Collector restricted to their district;
   Division Head to their division; State Admin/Cabinet Observer statewide.
3. Requests outside authorized scope return an explicit, unambiguous refusal.
4. Tool outputs are strictly marked as DATA to prevent prompt injection.
5. Every tool returns: {data, as_of, source_status}.
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, ConfigDict, model_validator
from sqlalchemy import select

from eureka.api.auth import parse_user_role
from eureka.hermes.agent_tools import tool_query_all_36_districts
from eureka.hermes.feedback_loop import _polarity_value
from eureka.scoring.scoring_engine import (
    WEIGHT_P1_RESPONSE_VELOCITY_SLA,
    WEIGHT_P2_EVIDENCE_GROUNDING,
    WEIGHT_P3_PUBLIC_SENTIMENT_RISK,
    CompositeScoringEngine,
)
from eureka.core.database import sync_db_context
from eureka.core.division_scope import (
    DIVISION_DISTRICT_MAP as DIVISION_DISTRICT_MAP,
    resolve_division_district_codes as _resolve_division_district_list,
)
from eureka.core.exceptions import DataValidationError
from eureka.core.reference_data import BORDERS, DISTRICTS, DISTRICT_ALIASES, VALID_DISTRICT_CODES, validate_district_code
from eureka.models.enums import UserRole
from eureka.models.orm import DEMO_ORIGIN, CanonicalEvent, FactCheckTicket



_DISTRICT_ROLES = {UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK}
_STATE_ROLES = {UserRole.DG_STATE_ADMIN, "Cabinet Observer", "State Director", "Director General"}
_COPILOT_ALIASES = {
    "role_dg_state_admin": UserRole.DG_STATE_ADMIN.value,
    "state admin": UserRole.DG_STATE_ADMIN.value,
    "role_division_head": UserRole.DIVISION_HEAD.value,
    "director konkan division": UserRole.DIVISION_HEAD.value,
    "role_dio_desk": UserRole.DIO_DESK.value,
    "dio": UserRole.DIO_DESK.value,
    "role_cabinet_observer": "Cabinet Observer",
    "cabinet_observer": "Cabinet Observer",
    "cabinet observer": "Cabinet Observer",
    "state_director": "State Director",
    "state director": "State Director",
    "director general": "Director General",
}


class CopilotPrincipal(BaseModel):
    """Authenticated user context extracted strictly from JWT bearer token."""
    username: str
    role: str
    district_code: Optional[str] = None
    division: Optional[str] = None

    @model_validator(mode="after")
    def _normalize_scope(self) -> "CopilotPrincipal":
        # Retrieval and tools share this principal. Never pass a partial role match downstream.
        key = self.role.strip().lower()
        try:
            self.role = parse_user_role(key).value
        except ValueError:
            self.role = _COPILOT_ALIASES.get(key, "Unrecognized")
        if key == "director_konkan" and not self.division:
            self.division = "Konkan"
        if self.role in _DISTRICT_ROLES:
            try:
                self.district_code = validate_district_code(self.district_code)
            except DataValidationError:
                self.district_code = None
        return self


def _officer_division(principal: CopilotPrincipal) -> Optional[str]:
    """A division claim can narrow a recognized role, never grant a role."""
    if principal.role == UserRole.DIVISION_HEAD or principal.role in _STATE_ROLES:
        return principal.division
    return None


def _scope_denied(message: str, as_of: str) -> Dict[str, Any]:
    return {"error": "PERMISSION_DENIED", "message": message, "as_of": as_of, "source_status": "unavailable"}


logger = logging.getLogger(__name__)

_NEIGHBOR_ADJACENCY: Dict[str, List[str]] = {}
for _b_pair in BORDERS:
    _src, _dst = _b_pair[0], _b_pair[1]
    _NEIGHBOR_ADJACENCY.setdefault(_src, [])
    if _dst not in _NEIGHBOR_ADJACENCY[_src]:
        _NEIGHBOR_ADJACENCY[_src].append(_dst)
    _NEIGHBOR_ADJACENCY.setdefault(_dst, [])
    if _src not in _NEIGHBOR_ADJACENCY[_dst]:
        _NEIGHBOR_ADJACENCY[_dst].append(_src)

# Comprehensive in-memory alias lookup loaded directly from authoritative reference data
ALIAS_TO_DISTRICT_CODE: Dict[str, str] = {}
for d in DISTRICTS:
    # d is (district_code, division_code, name_en, name_mr, former_name_en)
    code = d[0]
    ALIAS_TO_DISTRICT_CODE[d[2].strip().lower()] = code
    ALIAS_TO_DISTRICT_CODE[d[3].strip()] = code
    if d[4]:
        ALIAS_TO_DISTRICT_CODE[d[4].strip().lower()] = code

for alias_tuple in DISTRICT_ALIASES:
    # (alias_text, district_code, language, alias_type)
    alias_txt = alias_tuple[0].strip()
    code = alias_tuple[1]
    ALIAS_TO_DISTRICT_CODE[alias_txt.lower()] = code
    ALIAS_TO_DISTRICT_CODE[alias_txt] = code

# Additional Hindi / standard Devanagari transliteration variants
HINDI_VARIANTS = {
    "नागपुर": "MH-31",
    "अहिल्यानगर": "MH-25",
    "छत्रपती संभाजीनगर": "MH-17",
    "छत्रपति संभाजीनगर": "MH-17",
    "सोलापुर": "MH-09",
    "कोल्हापुर": "MH-10",
    "लातुर": "MH-13",
    "सांगली": "MH-11",
    "सातारा": "MH-08",
    "नासिक": "MH-21",
    "नाशिक": "MH-21",
}
for h_alias, h_code in HINDI_VARIANTS.items():
    ALIAS_TO_DISTRICT_CODE[h_alias] = h_code
    ALIAS_TO_DISTRICT_CODE[h_alias.lower()] = h_code


def normalize_district_code(code_or_name: str) -> Optional[str]:
    """Convert district code (e.g. MH-04) or English/Marathi name or alias into official MH-01..MH-36 code."""
    if not code_or_name:
        return None
    raw = code_or_name.strip()
    raw_upper = raw.upper()
    if raw_upper.startswith("MH-"):
        parts = raw_upper.split("-")
        if len(parts) == 2 and len(parts[1]) == 1:
            raw_upper = f"MH-0{parts[1]}"
        return raw_upper if raw_upper in VALID_DISTRICT_CODES else None

    raw_lower = raw.lower()
    if raw_lower in ALIAS_TO_DISTRICT_CODE:
        return ALIAS_TO_DISTRICT_CODE[raw_lower]
    if raw in ALIAS_TO_DISTRICT_CODE:
        return ALIAS_TO_DISTRICT_CODE[raw]

    # Search in all 36 districts
    try:
        res = tool_query_all_36_districts(include_metrics=False)
        for d in res.get("districts", []):
            if d["name_en"].upper() == raw_upper or d["name_mr"] == raw:
                return d["district_code"]
    except Exception:
        pass
    return None


def extract_districts_from_query(query: str, principal: Optional[CopilotPrincipal] = None) -> List[str]:
    """Extract all canonical MH-01..MH-36 districts mentioned in a multilingual query via district_tagger."""
    if not query:
        return []
    from eureka.copilot.policy_guardrail import _extract_district_mentions
    from eureka.ingestion.district_tagger import extract_district_codes_from_text

    # Normalize Devanagari/Arabic-Indic digits so MH-०३ / MH-03 both match cleanly
    norm_q = query.translate(str.maketrans("०१२३४५६७८९٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    # The output guardrail reads the same mentions, so a district it would withhold is also refused here.
    mentions = _extract_district_mentions(norm_q)
    ordered = [code for code in extract_district_codes_from_text(norm_q) if code in mentions]
    return ordered + sorted(mentions.difference(ordered))


def extract_district_from_query(query: str, principal: Optional[CopilotPrincipal] = None) -> Optional[str]:
    """Extract primary district code from a conversational query in Marathi, English, or MH-XX code format.
    If principal is scoped to a specific district and the query mentions an unauthorized district,
    the target requested district is extracted so authorization checks can reject it.
    """
    found_districts = extract_districts_from_query(query, principal)
    if not found_districts:
        return None

    # If principal has assigned district and query mentions another district, return that other district
    if principal and principal.district_code:
        for d in found_districts:
            if d.upper() != principal.district_code.upper():
                return d

    return found_districts[0]


def verify_district_authorization(principal: CopilotPrincipal, district_code: str) -> Optional[str]:
    """Verify if the authenticated principal is authorized to view data for the requested district.
    
    Returns None if authorized; returns an error refusal string if unauthorized.
    """
    # District Collector & DIO Desk are strictly bound to their assigned district
    if principal.role in _DISTRICT_ROLES:
        user_dist = (principal.district_code or "").upper()
        if user_dist not in VALID_DISTRICT_CODES or user_dist != district_code.upper():
            return (
                f"Access Denied: Officer '{principal.username}' ({principal.role}) is assigned to "
                f"district '{user_dist}', and cannot inspect the requested out-of-scope district."
            )
        return None

    # Division Head / Director Konkan is strictly bound to districts within their division
    if principal.role == UserRole.DIVISION_HEAD:
        user_div = _officer_division(principal)
        allowed_districts = _resolve_division_district_list(user_div)
        if district_code.upper() not in allowed_districts:
            return (
                f"Access Denied: Officer '{principal.username}' ({principal.role}) is assigned to "
                f"division '{user_div}', which does not include the requested out-of-scope district."
            )
        return None

    if principal.role in _STATE_ROLES:
        return None
    return "Access Denied: Unrecognized role clearance."


def get_source_status() -> str:
    """Returns 'live' if PostgreSQL is reachable, else 'demo' for CSV/SQLite offline fallback."""
    try:
        from eureka.core.database import sync_db_context
        from sqlalchemy import text
        with sync_db_context() as session:
            session.execute(text("SELECT 1"))
            return "live"
    except Exception:
        return "demo"


def build_tool_response(data: Any, status: Optional[str] = None) -> Dict[str, Any]:
    """Format standard tool response with timestamp and source status."""
    return {
        "data": data,
        "as_of": datetime.now(timezone.utc).isoformat(),
        "source_status": status if status else get_source_status(),
    }


# ==============================================================================
# 10 Governed Read-Only Tools (Pydantic Arguments with extra='forbid')
# ==============================================================================

PILLAR_MAX_POINTS = {
    "response_velocity_sla": round(100 * WEIGHT_P1_RESPONSE_VELOCITY_SLA),
    "evidence_grounding_provenance": round(100 * WEIGHT_P2_EVIDENCE_GROUNDING),
    "public_sentiment_risk": round(100 * WEIGHT_P3_PUBLIC_SENTIMENT_RISK),
}
PILLAR_ALIASES = {
    "volume": "evidence_grounding_provenance",
    "sentiment": "public_sentiment_risk",
    "crisis_sla": "response_velocity_sla",
}


def district_scorecards(**kwargs: Any) -> Dict[str, Any]:
    """District metrics in points: pillars out of 35, 35 and 30, adding up to an index out of 100."""
    if kwargs.get("sort_by") in PILLAR_ALIASES:
        kwargs["sort_by"] = PILLAR_ALIASES[kwargs["sort_by"]]
    res = tool_query_all_36_districts(**kwargs)
    for d in res["districts"]:
        if d["composite_index"] is not None:
            d["composite_index"] = round(100 * d["composite_index"], 2)
            d["pillars"] = {name: round(PILLAR_MAX_POINTS[name] * value, 2) for name, value in d["pillars"].items()}
        d["source_status"] = res["source_status"]
    overview = res.get("statewide_overview") or {}
    if overview.get("statewide_avg_composite_index") is not None:
        average = round(100 * overview["statewide_avg_composite_index"], 2)
        res["statewide_overview"] = {**overview, "statewide_avg_composite_index": average}
    return res


class LeagueTableArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    division: Optional[str] = Field(default=None, description="Optional division filter (e.g. Konkan, Pune)")
    sort_by: Optional[str] = Field(default="composite_index", description="Metric to sort by: composite_index, volume, sentiment, crisis_sla")
    view: Optional[str] = Field(default="bar", description="Preferred visual representation: 'bar', 'pie', 'donut', 'table'")


def tool_league_table(principal: CopilotPrincipal, args: LeagueTableArgs) -> Dict[str, Any]:
    """Fetch ranked leaderboard across Maharashtra districts scoped by caller permissions."""
    as_of = datetime.now(timezone.utc).isoformat()

    # Restrict Collector/DIO Desk to their own district
    if principal.role in _DISTRICT_ROLES:
        d_code = principal.district_code
        if d_code not in VALID_DISTRICT_CODES:
            return _scope_denied("District-scoped officer is missing a valid assigned district.", as_of)
        res = district_scorecards(include_metrics=True)
        status = res["source_status"]
        districts = [d for d in res.get("districts", []) if d["district_code"] == d_code]
        for d in districts:
            c = d.get("district_code", "MH-XX")
            d["evidence_id"] = f"E_{c}"
            d["source_table"] = "district_metrics"
            d["source_id"] = c
            d["as_of"] = as_of
            d["source_status"] = status
            d["source_url"] = f"/district/{c}"
        return build_tool_response({
            "scope": f"District {d_code} Authorized Scope Only",
            "total_districts": len(districts),
            "districts": districts,
        }, status=status)

    # Restrict Division Head to their division
    division = args.division
    if principal.role == UserRole.DIVISION_HEAD or principal.division:
        division = _officer_division(principal)
        if not _resolve_division_district_list(division):
            return _scope_denied("Division-scoped officer is missing a valid division.", as_of)
    elif principal.role not in _STATE_ROLES:
        return _scope_denied("Unrecognized role clearance.", as_of)

    res = district_scorecards(division=division, include_metrics=True, sort_by=args.sort_by or "composite_index")
    status = res["source_status"]
    districts = res.get("districts", [])
    for d in districts:
        c = d.get("district_code", "MH-XX")
        d["evidence_id"] = f"E_{c}"
        d["source_table"] = "district_metrics"
        d["source_id"] = c
        d["as_of"] = as_of
        d["source_status"] = status
        d["source_url"] = f"/district/{c}"
    resp = build_tool_response(res, status=status)
    if args.view:
        resp["view"] = args.view
    return resp


class DistrictProfileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str = Field(description="Official district code (e.g. MH-04) or district name")


def tool_district_profile(principal: CopilotPrincipal, args: DistrictProfileArgs) -> Dict[str, Any]:
    """Fetch full performance profile and 4-pillar breakdown for a district."""
    code = normalize_district_code(args.district_code) or args.district_code.upper()
    err = verify_district_authorization(principal, code)
    as_of = datetime.now(timezone.utc).isoformat()
    status = get_source_status()
    if err:
        return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "live"}

    res = district_scorecards(include_metrics=True)
    status = res["source_status"]
    for d in res.get("districts", []):
        if d["district_code"] == code:
            d["evidence_id"] = f"E_{code}"
            d["source_table"] = "districts"
            d["source_id"] = code
            d["as_of"] = as_of
            d["source_status"] = status
            d["source_url"] = f"/district/{code}"
            return build_tool_response(d, status=status)

    return {"error": "NOT_FOUND", "message": f"District '{args.district_code}' not found.", "as_of": as_of, "source_status": "unavailable"}


class PillarBreakdownArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str = Field(description="Official district code (e.g. MH-04)")
    pillar_name: Optional[str] = Field(default=None, description="Optional single pillar: volume, sentiment, crisis_sla")


def tool_pillar_breakdown(principal: CopilotPrincipal, args: PillarBreakdownArgs) -> Dict[str, Any]:
    """Deep-dive metrics on Volume, Sentiment, or Crisis SLA pillars."""
    code = normalize_district_code(args.district_code) or args.district_code.upper()
    err = verify_district_authorization(principal, code)
    as_of = datetime.now(timezone.utc).isoformat()
    status = get_source_status()
    if err:
        return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "live"}

    res = district_scorecards(include_metrics=True)
    status = res["source_status"]
    for d in res.get("districts", []):
        if d["district_code"] == code:
            pillars = d.get("pillars", {})
            raw = d.get("raw_metrics", {})
            if args.pillar_name:
                p_key = args.pillar_name.lower().strip()
                p_key = PILLAR_ALIASES.get(p_key, p_key)
                return build_tool_response({
                    "evidence_id": f"E_{code}_{p_key}",
                    "district_code": code,
                    "district_name": d["name_en"],
                    "pillar": p_key,
                    "score": pillars.get(p_key, 0.0),
                    "raw_metrics": raw,
                    "source_table": "district_pillars",
                    "source_id": f"{code}:{p_key}",
                    "as_of": as_of,
                    "source_status": status,
                    "source_url": f"/district/{code}",
                }, status=status)
            return build_tool_response({
                "evidence_id": f"E_{code}_pillars",
                "district_code": code,
                "district_name": d["name_en"],
                "composite_index": d.get("composite_index"),
                "pillars": pillars,
                "raw_metrics": raw,
                "source_table": "district_pillars",
                "source_id": code,
                "as_of": as_of,
                "source_status": status,
                "source_url": f"/district/{code}",
            }, status=status)

    return {"error": "NOT_FOUND", "message": f"District '{code}' not found.", "as_of": as_of, "source_status": "unavailable"}


class TrendArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str = Field(description="Official district code (e.g. MH-04)")
    metric: str = Field(description="Metric to evaluate: composite_index, volume, sentiment, crisis_sla")
    days: Optional[int] = Field(default=30, ge=1, le=90, description="Window in days (1-90)")


IST = timezone(timedelta(hours=5, minutes=30))


def _daily_event_series(district_code: str, days: int) -> List[Dict[str, Any]]:
    """Recorded events per IST day for one district; days without events are zero."""
    today = datetime.now(IST).date()
    start = today - timedelta(days=days - 1)
    polarities: Dict[str, List[Optional[float]]] = {
        (start + timedelta(days=i)).isoformat(): [] for i in range(days)
    }
    with sync_db_context() as session:
        events = session.scalars(
            select(CanonicalEvent).where(
                CanonicalEvent.district_code == district_code,
                CanonicalEvent.first_detected_at >= datetime.combine(start, datetime.min.time(), IST).astimezone(timezone.utc),
            )
        )
        for event in events:
            detected = event.first_detected_at
            if detected.tzinfo is None:
                detected = detected.replace(tzinfo=timezone.utc)
            day = detected.astimezone(IST).date().isoformat()
            if day in polarities:
                polarities[day].append(_polarity_value(event))
    series = []
    for day, values in polarities.items():
        known = [v for v in values if v is not None]
        series.append({
            "day": day,
            "events": len(values),
            "mean_sentiment": round(sum(known) / len(known), 3) if known else None,
        })
    return series


def tool_trend(principal: CopilotPrincipal, args: TrendArgs) -> Dict[str, Any]:
    """Daily recorded events and sentiment for a district, with its current composite index."""
    code = normalize_district_code(args.district_code) or args.district_code.upper()
    err = verify_district_authorization(principal, code)
    as_of = datetime.now(timezone.utc).isoformat()
    if err:
        return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "live"}

    days = args.days or 30
    try:
        series = _daily_event_series(code, days)
    except Exception as exc:
        logger.warning("Trend history unavailable: %s", exc)
        return {
            "error": "DATA_UNAVAILABLE",
            "message": "Daily event history is currently unavailable.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    metric = "sentiment" if args.metric == "sentiment" else "volume"
    value_key = "mean_sentiment" if metric == "sentiment" else "events"
    has_events = any(point["events"] for point in series)
    points = [{"day": p["day"], "value": p[value_key]} for p in series if p[value_key] is not None]
    gaps = []
    if not has_events:
        gaps.append(f"No events were recorded for this district in the last {days} days.")
    if args.metric not in ("sentiment", "volume"):
        gaps.append("Daily history is not recorded for the index, so daily recorded events are shown instead.")

    card = tool_district_profile(principal, DistrictProfileArgs(district_code=code))
    profile = card.get("data") or {}
    return build_tool_response({
        "evidence_id": f"E_trend_{code}_{metric}",
        "district_code": code,
        "name_en": profile.get("name_en", code),
        "metric": metric,
        "days": days,
        "event_count": sum(p["events"] for p in series),
        "composite_index": profile.get("composite_index"),
        "points": points if has_events else [],
        "gaps": gaps,
        "source_table": "canonical_events",
        "source_id": f"{code}:{metric}",
        "as_of": as_of,
        "source_url": f"/district/{code}",
    }, status=card["source_status"])


class CompareDistrictsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_codes: List[str] = Field(min_length=2, max_length=5, description="List of 2 to 5 district codes to compare")


def tool_compare_districts(principal: CopilotPrincipal, args: CompareDistrictsArgs) -> Dict[str, Any]:
    """Compare performance across 2 to 5 districts."""
    normalized = []
    as_of = datetime.now(timezone.utc).isoformat()
    status = get_source_status()
    for d in args.district_codes:
        c = normalize_district_code(d) or d.upper()
        err = verify_district_authorization(principal, c)
        if err:
            return {"error": "PERMISSION_DENIED", "message": f"Comparison refused: {err}", "as_of": as_of, "source_status": "live"}
        normalized.append(c)

    res = district_scorecards(include_metrics=True)
    status = res["source_status"]
    matched = [d for d in res.get("districts", []) if d["district_code"] in normalized]
    for d in matched:
        c = d.get("district_code", "MH-XX")
        d["evidence_id"] = f"E_{c}"
        d["source_table"] = "district_metrics"
        d["source_id"] = c
        d["as_of"] = as_of
        d["source_status"] = status
        d["source_url"] = f"/district/{c}"
    return build_tool_response({
        "comparison_count": len(matched),
        "districts": matched,
    }, status=status)


class ActiveRumorsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: Optional[str] = Field(default=None, description="Optional district code")


def tool_active_rumors(principal: CopilotPrincipal, args: ActiveRumorsArgs) -> Dict[str, Any]:
    """Retrieve unrefuted fact-check tickets and SLA countdowns."""
    as_of = datetime.now(timezone.utc).isoformat()
    district_code = normalize_district_code(args.district_code) if args.district_code else None
    if args.district_code and not district_code:
        return {
            "error": "INVALID_DISTRICT",
            "message": "A canonical Maharashtra district code or name is required.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    if district_code:
        err = verify_district_authorization(principal, district_code)
        if err:
            return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "unavailable"}
        allowed_codes = [district_code]
    elif principal.role in _DISTRICT_ROLES:
        district_code = principal.district_code
        if district_code not in VALID_DISTRICT_CODES:
            return _scope_denied("District-scoped officer is missing a valid assigned district.", as_of)
        allowed_codes = [district_code]
    elif principal.role == UserRole.DIVISION_HEAD or principal.division:
        division = _officer_division(principal)
        allowed_codes = _resolve_division_district_list(division)
        if not allowed_codes:
            return _scope_denied("Division-scoped officer is missing a valid division.", as_of)
    elif principal.role in _STATE_ROLES:
        allowed_codes = [district[0] for district in DISTRICTS]
    else:
        return _scope_denied("Unrecognized role clearance.", as_of)

    try:
        with sync_db_context() as session:
            rows = session.execute(
                select(FactCheckTicket, CanonicalEvent)
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(
                    CanonicalEvent.district_code.in_(allowed_codes),
                    FactCheckTicket.is_rumor.is_(True),
                    FactCheckTicket.origin.is_distinct_from(DEMO_ORIGIN),
                    FactCheckTicket.refuted_at.is_(None),
                    FactCheckTicket.status.in_(("OPEN", "IN_PROGRESS", "open", "in_progress", "pending_review")),
                )
                .order_by(FactCheckTicket.event_timestamp.desc(), FactCheckTicket.id.asc())
                .limit(250)
            ).all()
    except Exception as exc:
        logger.warning("Active rumor ticket query unavailable: %s", exc)
        return {
            "error": "DATA_UNAVAILABLE",
            "message": "Live fact-check tickets are unavailable.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    from eureka.hermes.dm_pipeline_manager import HermesDMPipelineManager

    tickets = []
    for ticket, event in rows:
        sla = HermesDMPipelineManager.calculate_sla_status(ticket.event_timestamp)
        tickets.append({
            "evidence_id": f"E_{ticket.id}",
            "ticket_id": str(ticket.id),
            "claim_text": ticket.claim_text,
            "district_code": event.district_code,
            "status": str(getattr(ticket.status, "value", ticket.status)),
            "sla_remaining_formatted": sla["sla_remaining_formatted"],
            "urgency_level": sla["urgency_level"],
            "is_expired": sla["is_expired"],
            "source_table": "fact_check_tickets",
            "source_id": str(ticket.id),
            "as_of": as_of,
            "source_status": "live",
            "source_url": f"/sources/ticket/{ticket.id}",
        })

    from eureka.copilot.news import mark_samples

    marked = mark_samples([{"source_id": str(getattr(event, "id", "")), "ticket": row} for row, (_ticket, event) in zip(tickets, rows)])
    for entry in marked:
        entry["ticket"]["sample"] = bool(entry.get("sample"))

    return build_tool_response({
        "scope": district_code or principal.division or "Authorized Scope",
        "district_code": district_code,
        "total_tickets": len(tickets),
        "tickets": tickets,
        "source_status": "live",
    }, status="live")


class ForecastArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str = Field(description="Official district code (e.g. MH-04)")


_FORECAST_MAX_AGE_SECONDS = 6 * 60 * 60


def _validated_forecast_artifact() -> Optional[Dict[str, Any]]:
    """Return a current forecast or stale diagnostics without any district data."""
    configured_path = os.getenv("STGNN_FORECAST_ARTIFACT")
    default_dir = Path(__file__).resolve().parents[3] / "artifacts"
    if configured_path:
        candidates = [Path(configured_path)]
    else:
        candidates = sorted(
            default_dir.glob("stgnn_forecast*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )

    canonical_codes = [district[0] for district in DISTRICTS]
    now = datetime.now(timezone.utc)
    stale_age = None
    for path in candidates:
        try:
            artifact = json.loads(path.read_text(encoding="utf-8"))
            districts = artifact.get("district_risk_matrix")
            if (
                artifact.get("provenance") != "live_temporal_db"
                or artifact.get("forecast_horizon_hours") != 6
                or not isinstance(districts, list)
                or [item.get("district_code") for item in districts] != canonical_codes
                or any(
                    type(item.get("risk_score")) not in (int, float)
                    or not 0 <= item["risk_score"] <= 1
                    for item in districts
                )
            ):
                logger.warning("Ignoring invalid StGNN forecast artifact")
                continue
            # A copied artifact can have a fresh mtime long after its horizon expires.
            issued = datetime.fromisoformat(artifact.get("forecast_timestamp", "").replace("Z", "+00:00"))
            if issued.tzinfo is None or issued > now:
                continue
            age = int((now - issued).total_seconds())
            if age >= _FORECAST_MAX_AGE_SECONDS:
                stale_age = age if stale_age is None else min(stale_age, age)
                continue
            return artifact
        except (OSError, ValueError, TypeError, AttributeError):
            logger.warning("Could not read or validate StGNN forecast artifact")
    if stale_age is not None:
        return {
            "error": "FORECAST_UNAVAILABLE",
            "reason": "stale_artifact",
            "artifact_age_seconds": stale_age,
            "max_age_seconds": _FORECAST_MAX_AGE_SECONDS,
        }
    return None


def _run_live_forecast() -> Dict[str, Any]:
    from eureka.processor.stgnn_dataset import EurekaTemporalDatasetBuilder
    from eureka.processor.stgnn_model import EurekaA3TGCN
    from eureka.processor.stgnn_trainer import (
        DEFAULT_WEIGHTS_PATH,
        HAS_TORCH,
        infer_risk_diffusion,
    )

    if not HAS_TORCH:
        raise RuntimeError("PyTorch is unavailable.")
    if not Path(DEFAULT_WEIGHTS_PATH).is_file():
        raise FileNotFoundError("No trained StGNN checkpoint is available.")
    dataset = EurekaTemporalDatasetBuilder(periods=12, forecast_horizon_hours=6).build_dataset_from_postgres()
    model = EurekaA3TGCN(in_channels=3, hidden_dim_1=32, hidden_dim_2=16, periods=12, out_features=2)
    model.load_weights(DEFAULT_WEIGHTS_PATH)
    return infer_risk_diffusion(dataset, model=model, source_provenance="live_temporal_db")


def tool_forecast(principal: CopilotPrincipal, args: ForecastArgs) -> Dict[str, Any]:
    """Retrieve 6-hour spatio-temporal AI rumor diffusion forecast."""
    code = normalize_district_code(args.district_code) or args.district_code.upper()
    err = verify_district_authorization(principal, code)
    as_of = datetime.now(timezone.utc).isoformat()
    if err:
        return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "live"}

    forecast = _validated_forecast_artifact()
    source_table = "stgnn_forecast_artifacts"
    if forecast is None or forecast.get("error"):
        diagnostics = forecast or {}
        try:
            forecast = _run_live_forecast()
            source_table = "live_temporal_db"
        except Exception:
            logger.warning("Live StGNN forecast is unavailable")
            return {
                **diagnostics,
                "error": "FORECAST_UNAVAILABLE",
                "message": "No validated live forecast artifact or usable live model/data is available.",
                "district_code": code,
                "as_of": as_of,
                "source_status": "unavailable",
            }

    district = next(
        (item for item in forecast["district_risk_matrix"] if item["district_code"] == code),
        None,
    )
    if district is None:
        return {
            "error": "NOT_FOUND",
            "message": f"District '{code}' is not present in the validated forecast.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    risk = float(district["risk_score"])
    velocity = "HIGH" if risk >= 0.75 else "MODERATE" if risk >= 0.4 else "LOW"
    authorized_contagion = [
        nb
        for nb in _NEIGHBOR_ADJACENCY.get(code, [])
        if verify_district_authorization(principal, nb) is None
    ][:3]
    response = build_tool_response({
        "evidence_id": f"E_forecast_{code}",
        "district_code": code,
        "forecast_window": "6-Hour Predictive Horizon",
        "diffusion_risk_index": risk,
        "spread_velocity": velocity,
        "predicted_contagion_districts": authorized_contagion,
        "model": "Eureka-A3TGCN",
        "provenance": "live_temporal_db",
        "source_table": source_table,
        "source_id": forecast.get("forecast_timestamp", code),
        "as_of": forecast.get("forecast_timestamp", as_of),
        "source_status": "live",
        "source_url": f"/district/{code}/forecast",
        "forecasted_volume_6h": district.get("forecasted_volume_6h"),
        "forecasted_rumors_6h": district.get("forecasted_rumors_6h"),
    }, status="live")
    response["as_of"] = response["data"]["as_of"]
    return response


class NeighborsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str = Field(description="Official district code (e.g. MH-04)")
    max_hops: Optional[int] = Field(default=1, ge=1, le=2, description="Max neighbor hops (1 or 2)")


def tool_neighbors(principal: CopilotPrincipal, args: NeighborsArgs) -> Dict[str, Any]:
    """Retrieve physical geographic border neighbors from adjacency topology."""
    code = normalize_district_code(args.district_code) or args.district_code.upper()
    err = verify_district_authorization(principal, code)
    as_of = datetime.now(timezone.utc).isoformat()
    status = get_source_status()
    if err:
        return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "live"}

    hops = min(2, args.max_hops or 1)

    # Canonical physical land borders mapping from reference_data.BORDERS
    all_districts = tool_query_all_36_districts(include_metrics=False).get("districts", [])
    district_dict = {d["district_code"]: d["name_en"] for d in all_districts}

    first_hop = [
        neighbor for neighbor in _NEIGHBOR_ADJACENCY.get(code, [])
        if verify_district_authorization(principal, neighbor) is None
    ]
    nodes = [{"id": code, "label": district_dict.get(code, code), "type": "target"}]
    edges = []

    for neighbor in first_hop:
        nodes.append({"id": neighbor, "label": district_dict.get(neighbor, neighbor), "type": "neighbor_1"})
        edges.append({"from": code, "to": neighbor, "relation": "BORDERS"})

    if hops == 2:
        for n1 in list(first_hop):
            second_hop = _NEIGHBOR_ADJACENCY.get(n1, [])
            for n2 in second_hop:
                if verify_district_authorization(principal, n2):
                    continue
                if n2 != code and n2 not in [node["id"] for node in nodes]:
                    nodes.append({"id": n2, "label": district_dict.get(n2, n2), "type": "neighbor_2"})
                    edges.append({"from": n1, "to": n2, "relation": "BORDERS"})

    return build_tool_response({
        "evidence_id": f"E_neighbors_{code}",
        "district_code": code,
        "max_hops": hops,
        "total_neighbors": len(nodes) - 1,
        "nodes": nodes,
        "edges": edges,
        "source_table": "district_boundaries",
        "source_id": code,
        "as_of": as_of,
        "source_status": status,
        "source_url": f"/district/{code}/neighbors",
    }, status=status)


class DivisionRollupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    division: str = Field(description="Division name: Konkan, Pune, Nashik, Chhatrapati Sambhajinagar, Amravati, Nagpur")


def tool_division_rollup(principal: CopilotPrincipal, args: DivisionRollupArgs) -> Dict[str, Any]:
    """Aggregate metrics across all districts in an administrative revenue division."""
    div_name = args.division.strip()
    as_of = datetime.now(timezone.utc).isoformat()

    if principal.role != UserRole.DIVISION_HEAD and principal.role not in _STATE_ROLES:
        return _scope_denied("Division rollup requires Division Head or statewide clearance.", as_of)
    if principal.role == UserRole.DIVISION_HEAD or principal.division:
        user_div = _officer_division(principal)
        requested = set(_resolve_division_district_list(div_name))
        if not requested or not requested <= set(_resolve_division_district_list(user_div)):
            return _scope_denied("Requested division is outside the assigned scope.", as_of)

    res = district_scorecards(division=div_name, include_metrics=True)
    status = res["source_status"]
    districts = res.get("districts", [])
    if not districts:
        return {"error": "NOT_FOUND", "message": f"No districts found for division '{div_name}'.", "as_of": as_of, "source_status": "unavailable"}

    for d in districts:
        c = d.get("district_code", "MH-XX")
        d["evidence_id"] = f"E_{c}"
        d["source_table"] = "district_metrics"
        d["source_id"] = c
        d["as_of"] = as_of
        d["source_status"] = status
        d["source_url"] = f"/district/{c}"

    scores = [d["composite_index"] for d in districts if d["composite_index"] is not None]
    avg_score = round(sum(scores) / len(scores), 2) if scores else None
    return build_tool_response({
        "evidence_id": f"E_division_{div_name}",
        "division": div_name,
        "district_count": len(districts),
        "average_composite_index": avg_score,
        "scored_district_count": len(scores),
        "districts": districts,
        "source_table": "division_rollups",
        "source_id": div_name,
        "as_of": as_of,
        "source_status": status,
        "source_url": f"/division/{div_name}",
    }, status=status)


class DossierSummaryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str = Field(description="Official district code (e.g. MH-04)")


def tool_dossier_summary(principal: CopilotPrincipal, args: DossierSummaryArgs) -> Dict[str, Any]:
    """Comprehensive executive intelligence dossier combining scores, rumors, and border risk."""
    code = normalize_district_code(args.district_code) or args.district_code.upper()
    err = verify_district_authorization(principal, code)
    as_of = datetime.now(timezone.utc).isoformat()
    status = get_source_status()
    if err:
        return {"error": "PERMISSION_DENIED", "message": err, "as_of": as_of, "source_status": "live"}

    profile = tool_district_profile(principal, DistrictProfileArgs(district_code=code))
    rumors = tool_active_rumors(principal, ActiveRumorsArgs(district_code=code))
    forecast = tool_forecast(principal, ForecastArgs(district_code=code))

    return build_tool_response({
        "evidence_id": f"E_dossier_{code}",
        "district_code": code,
        "profile": profile.get("data", {}),
        "rumors": rumors.get("data", {}),
        "diffusion_forecast": forecast.get("data", {}),
        "source_table": "intelligence_dossiers",
        "source_id": code,
        "as_of": as_of,
        "source_status": status,
        "source_url": f"/district/{code}",
    }, status=status)


# Tool catalog mapping for dispatch
COPILOT_TOOLS_MAP = {
    "league_table": (LeagueTableArgs, tool_league_table),
    "district_profile": (DistrictProfileArgs, tool_district_profile),
    "pillar_breakdown": (PillarBreakdownArgs, tool_pillar_breakdown),
    "trend": (TrendArgs, tool_trend),
    "compare_districts": (CompareDistrictsArgs, tool_compare_districts),
    "active_rumors": (ActiveRumorsArgs, tool_active_rumors),
    "forecast": (ForecastArgs, tool_forecast),
    "neighbors": (NeighborsArgs, tool_neighbors),
    "division_rollup": (DivisionRollupArgs, tool_division_rollup),
    "dossier_summary": (DossierSummaryArgs, tool_dossier_summary),
    "search_media_and_text": (
        __import__("eureka.copilot.retrieval_tool", fromlist=["SearchMediaAndTextArgs", "tool_search_media_and_text"]).SearchMediaAndTextArgs,
        __import__("eureka.copilot.retrieval_tool", fromlist=["SearchMediaAndTextArgs", "tool_search_media_and_text"]).tool_search_media_and_text,
    ),
    "extreme_compare_districts": (
        __import__("eureka.copilot.analytical_tools", fromlist=["ExtremeCompareArgs", "tool_extreme_compare_districts"]).ExtremeCompareArgs,
        __import__("eureka.copilot.analytical_tools", fromlist=["ExtremeCompareArgs", "tool_extreme_compare_districts"]).tool_extreme_compare_districts,
    ),
    "graph_spillover_analysis": (
        __import__("eureka.copilot.analytical_tools", fromlist=["GraphSpilloverArgs", "tool_graph_spillover_analysis"]).GraphSpilloverArgs,
        __import__("eureka.copilot.analytical_tools", fromlist=["GraphSpilloverArgs", "tool_graph_spillover_analysis"]).tool_graph_spillover_analysis,
    ),
    "temporal_anomaly_drilldown": (
        __import__("eureka.copilot.analytical_tools", fromlist=["TemporalAnomalyArgs", "tool_temporal_anomaly_drilldown"]).TemporalAnomalyArgs,
        __import__("eureka.copilot.analytical_tools", fromlist=["TemporalAnomalyArgs", "tool_temporal_anomaly_drilldown"]).tool_temporal_anomaly_drilldown,
    ),
    "rebuttal_impact_audit": (
        __import__("eureka.copilot.analytical_tools", fromlist=["RebuttalImpactAuditArgs", "tool_rebuttal_impact_audit"]).RebuttalImpactAuditArgs,
        __import__("eureka.copilot.analytical_tools", fromlist=["RebuttalImpactAuditArgs", "tool_rebuttal_impact_audit"]).tool_rebuttal_impact_audit,
    ),
    "scheme_grievance_matrix": (
        __import__("eureka.copilot.analytical_tools", fromlist=["SchemeGrievanceMatrixArgs", "tool_scheme_grievance_matrix"]).SchemeGrievanceMatrixArgs,
        __import__("eureka.copilot.analytical_tools", fromlist=["SchemeGrievanceMatrixArgs", "tool_scheme_grievance_matrix"]).tool_scheme_grievance_matrix,
    ),
}


def get_copilot_function_declarations() -> List[Dict[str, Any]]:
    """Return OpenAPI function calling specifications for the 19 governed tools."""
    return [
        {
            "name": "public_records",
            "description": "Published grievance counts by department or district, and official hoarding lists. Not for scheme matrices or scores.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "enum": ["grievances", "hoardings"]},
                    "district_codes": {"type": "array", "items": {"type": "string"}, "description": "District codes such as MH-04, or empty for all"},
                    "by_district": {"type": "boolean", "description": "Compare districts instead of departments"},
                },
                "required": ["subject"],
            },
        },
        {
            "name": "verified_share",
            "description": "Count how many collected headlines are verified, next to the official releases. Use for the share of verified news.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_codes": {"type": "array", "items": {"type": "string"}, "description": "District codes such as MH-09, or empty for all"},
                    "start": {"type": "string", "description": "First day, YYYY-MM-DD"},
                    "end": {"type": "string", "description": "Last day, YYYY-MM-DD"},
                },
            },
        },
        {
            "name": "sentiment_overview",
            "description": "Count collected news headlines by tone and list the headlines behind it. Use for public mood and its reasons.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic words, or empty for all news"},
                    "district_codes": {"type": "array", "items": {"type": "string"}, "description": "District codes such as MH-03, or empty for all"},
                    "start": {"type": "string", "description": "First day, YYYY-MM-DD"},
                    "end": {"type": "string", "description": "Last day, YYYY-MM-DD"},
                },
            },
        },
        {
            "name": "records_overview",
            "description": "Count and list DGIPR's official releases by district, date and topic. Use for news, events and announcements, not scores.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic words, or empty for all releases"},
                    "district_codes": {"type": "array", "items": {"type": "string"}, "description": "District codes such as MH-07, or empty for all"},
                    "start": {"type": "string", "description": "First day, YYYY-MM-DD"},
                    "end": {"type": "string", "description": "Last day, YYYY-MM-DD"},
                    "group": {"type": "string", "enum": ["time", "district", "heatmap"], "description": "What the chart compares"},
                },
            },
        },
        {
            "name": "league_table",
            "description": "Fetch ranked performance leaderboard across Maharashtra districts, optionally filtered by revenue division.",
            "parameters": {
                "type": "object",
                "properties": {
                    "division": {"type": "string", "description": "Optional revenue division: Konkan, Pune, Nashik, Chhatrapati Sambhajinagar, Amravati, Nagpur"},
                    "sort_by": {"type": "string", "description": "composite_index, volume, sentiment, or crisis_sla"},
                },
            },
        },
        {
            "name": "district_profile",
            "description": "Fetch complete performance summary and 4-pillar scores for a specific Maharashtra district.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code (e.g. MH-04) or district name (e.g. Palghar)"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "pillar_breakdown",
            "description": "Inspect granular metrics for a district across Volume, Net Sentiment, or Crisis SLA pillars.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code (e.g. MH-04)"},
                    "pillar_name": {"type": "string", "description": "volume, sentiment, or crisis_sla"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "trend",
            "description": "Fetch historical 30-day performance trend line for a district metric.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code (e.g. MH-04)"},
                    "metric": {"type": "string", "description": "composite_index, volume, sentiment, or crisis_sla"},
                    "days": {"type": "integer", "description": "Number of days (default 30)"},
                },
                "required": ["district_code", "metric"],
            },
        },
        {
            "name": "compare_districts",
            "description": "Side-by-side comparison of 2 to 5 authorized districts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_codes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of 2 to 5 district codes",
                    },
                },
                "required": ["district_codes"],
            },
        },
        {
            "name": "active_rumors",
            "description": "Query unrefuted fact-check claims and pending 90-minute SLA crisis tickets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "Optional district code filter"},
                },
            },
        },
        {
            "name": "forecast",
            "description": "Retrieve 6-hour spatio-temporal AI rumor diffusion forecast for a district.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code (e.g. MH-04)"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "neighbors",
            "description": "Retrieve physical border neighbor graph (up to 2 hops) for geographical risk analysis.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code (e.g. MH-04)"},
                    "max_hops": {"type": "integer", "description": "Max hops: 1 or 2"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "division_rollup",
            "description": "Fetch aggregated high-level governance metrics for an entire revenue division.",
            "parameters": {
                "type": "object",
                "properties": {
                    "division": {"type": "string", "description": "Division name: Konkan, Pune, Nashik, Chhatrapati Sambhajinagar, Amravati, Nagpur"},
                },
                "required": ["division"],
            },
        },
        {
            "name": "dossier_summary",
            "description": "Generate an executive intelligence dossier combining profile, active rumors, and diffusion forecast.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code (e.g. MH-04)"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "search_media_and_text",
            "description": "Search text and media intelligence streams (clippings, claims, transcripts, news) with RBAC scope filtering.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query keywords or topic in Marathi, Hindi, or English"},
                    "district_code": {"type": "string", "description": "Optional district code (e.g. MH-04)"},
                    "division": {"type": "string", "description": "Optional revenue division"},
                    "days": {"type": "integer", "description": "Lookback window in days (default 30)"},
                },
                "required": ["query"],
            },
        },
        {
            "name": "extreme_compare_districts",
            "description": "Deep analytical comparison across 2 to 5 authorized districts with event volume, sentiment polarity, crisis alerts, STGNN risk, and recurring themes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_codes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of 2 to 5 district codes or names",
                    },
                    "window_days": {"type": "integer", "description": "Lookback window in days (1-90, default 30)"},
                },
                "required": ["district_codes"],
            },
        },
        {
            "name": "graph_spillover_analysis",
            "description": "Analyze cross-border rumor & negative sentiment contagion risk from Neo4j BORDERS neighbors within caller RBAC scope.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "Target district code (e.g. MH-03)"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "temporal_anomaly_drilldown",
            "description": "Drill down into peak negative-sentiment inflection days, crisis alert triggers, and driving headlines for a district.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "Target district code (e.g. MH-04)"},
                    "window_days": {"type": "integer", "description": "Lookback window in days (default 14)"},
                },
                "required": ["district_code"],
            },
        },
        {
            "name": "rebuttal_impact_audit",
            "description": "Audit 24h & 72h pre/post-rebuttal sentiment deltas and 90-minute SLA adherence for fact-check tickets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "Optional district code filter"},
                },
            },
        },
        {
            "name": "scheme_grievance_matrix",
            "description": "Cross-tabulate a policy or scheme topic across authorized districts using 3-way hybrid retrieval and canonical events.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Policy, scheme, or grievance topic"},
                    "district_codes": {"type": "array", "items": {"type": "string"}, "description": "Optional list of district codes"},
                },
                "required": ["topic"],
            },
        },
    ]
