"""Hermes: Project EUREKA Deterministic Execution Tools.

Exposes deterministic Python tools callable by the Hermes Agent runtime:
1. tool_translate_and_normalize(raw_text: str): Google AI Studio translation.
2. tool_stage_dm_rebuttal(ticket_id: str, district_code: str, draft_text: str): PostgreSQL staging.
3. tool_execute_dm_signoff(ticket_id: str, reviewer_id: str, role: str, district_code: str, action: str):
   Enforces strict RBAC district scoping, 90-minute SLA status, human review logging, and outbox CDC.
4. tool_sync_neo4j_nodes(district_code: str, event_id: str, claim_text: str): Neo4j graph synchronization.
"""

import logging
import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional
from sqlalchemy import select

from eureka.core.database import sync_db_context
from eureka.core.neo4j_driver import Neo4jGraphService
from eureka.core.reference_data import validate_district_code
from eureka.llm.multilingual_translator import translate_and_normalize_indic
from eureka.models.entities import (
    CanonicalEvent,
    FactCheckTicket,
    HumanReviewAction,
    OutboxEvent,
)
from eureka.models.orm import District
from eureka.models.enums import (
    AggregateType,
    FactCheckTicketStatus,
    OutboxEventStatus,
    UserRole,
)

logger = logging.getLogger("eureka.hermes.agent_tools")


def tool_translate_and_normalize(raw_text: str) -> Dict[str, Any]:
    """Calls Google AI Studio (gemini-flash-latest) to translate and normalize Indic regional content.

    Returns:
        dict: Strict JSON with keys:
            {"marathi_text": "...", "english_text": "...", "detected_dialect": "...", "extracted_district_code": "MH-XX"}
    """
    return translate_and_normalize_indic(raw_text)


def _resolve_exact_ticket(session, ticket_id: str) -> Optional[FactCheckTicket]:
    """Resolve a ticket only by its complete database UUID."""
    raw_id = str(ticket_id or "").strip()
    if not raw_id:
        return None
    try:
        uid = uuid.UUID(raw_id)
    except (ValueError, TypeError, AttributeError):
        return None
    return session.query(FactCheckTicket).filter(FactCheckTicket.id == uid).first()


def tool_stage_dm_rebuttal(ticket_id: str, district_code: str, draft_text: str) -> Dict[str, Any]:
    """Updates fact_check_tickets in PostgreSQL setting resolution_notes = draft_text and status = 'pending_review'."""
    logger.info("Staging DM rebuttal for ticket=%s, district=%s", ticket_id, district_code)
    canonical_district = validate_district_code(district_code)
    with sync_db_context() as session:
        ticket = _resolve_exact_ticket(session, ticket_id)
        if not ticket:
            return {
                "status": "error",
                "message": f"FactCheckTicket '{ticket_id}' not found.",
                "ticket_id": ticket_id,
            }

        target_district_code = None
        if ticket.canonical_event and ticket.canonical_event.district_code:
            target_district_code = ticket.canonical_event.district_code.upper()
        if not target_district_code or canonical_district.upper() != target_district_code:
            raise PermissionError(
                f"RBAC Violation: District '{canonical_district}' cannot stage rebuttal for ticket '{ticket_id}' belonging to '{target_district_code}'."
            )

        ticket.resolution_notes = draft_text
        ticket.status = "pending_review"
        session.commit()

        return {
            "status": "success",
            "ticket_id": str(ticket.id),
            "district_code": canonical_district,
            "draft_text": draft_text,
            "ticket_status": "pending_review",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }


def tool_execute_dm_signoff(
    ticket_id: str,
    reviewer_id: str,
    role: str,
    district_code: str,
    action: str = "authorize",
) -> Dict[str, Any]:
    """Executes District Magistrate / Collector signoff on a crisis fact check ticket.

    Enforces:
    1. ROLE_DISTRICT_COLLECTOR can ONLY review tickets belonging to their assigned district.
    2. Calculates whether rebuttal was completed within the 90-minute Crisis SLA window.
    3. Sets ticket status = 'approved', logs to human_review_actions, and queues an outbox_events row.
    """
    logger.info("Executing DM signoff: ticket=%s, reviewer=%s, role=%s, district=%s, action=%s",
                ticket_id, reviewer_id, role, district_code, action)

    # Normalize role string
    is_collector = "collector" in role.lower() or role in ["ROLE_DISTRICT_COLLECTOR", UserRole.DISTRICT_COLLECTOR]
    is_admin = "admin" in role.lower() or role in ["ROLE_STATE_ADMIN", UserRole.DG_STATE_ADMIN]
    if not (is_collector or is_admin):
        raise PermissionError("Only a District Collector or State Admin may sign off a ticket.")
    canonical_district = validate_district_code(district_code)

    with sync_db_context() as session:
        ticket = _resolve_exact_ticket(session, ticket_id)
        if not ticket:
            return {
                "status": "error",
                "message": f"FactCheckTicket '{ticket_id}' not found.",
            }

        target_district_code = None
        if ticket.canonical_event and ticket.canonical_event.district_code:
            target_district_code = ticket.canonical_event.district_code.upper()

        # Strict RBAC Scoping Enforcement
        if not target_district_code or (
            is_collector and not is_admin and canonical_district.upper() != target_district_code
        ):
            err_msg = (
                f"RBAC Violation: Collector {reviewer_id} (assigned to {canonical_district}) "
                f"is not authorized to sign off on ticket {ticket_id} for district {target_district_code}."
            )
            logger.warning(err_msg)
            raise PermissionError(err_msg)

        now = datetime.now(timezone.utc)
        event_time = ticket.event_timestamp
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=timezone.utc)

        # 90-Minute Crisis SLA check
        elapsed = (now - event_time).total_seconds()
        refuted_within_sla = elapsed <= (90 * 60)

        prev_status = str(ticket.status)
        ticket.refuted_at = now
        ticket.refuted_within_sla_90m = refuted_within_sla
        ticket.status = "approved"

        # Immutable Audit Log
        review_action = HumanReviewAction(
            entity_type="fact_check_ticket",
            entity_id=ticket.id,
            reviewer_id=reviewer_id,
            role=UserRole.DISTRICT_COLLECTOR if is_collector else UserRole.DG_STATE_ADMIN,
            previous_state=prev_status,
            new_state="approved",
            action_taken=action,
            comments=f"Official {action} by {reviewer_id} ({role}) for district {district_code}",
            created_at=now,
        )
        session.add(review_action)

        # Transactional Outbox Event for Neo4j CDC
        outbox_event = OutboxEvent(
            aggregate_type=AggregateType.CANONICAL_EVENT,
            aggregate_id=str(ticket.canonical_event_id),
            event_type="APPROVED",
            payload={
                "ticket_id": str(ticket.id),
                "canonical_event_id": str(ticket.canonical_event_id),
                "district_code": target_district_code or district_code,
                "action": action,
                "reviewer_id": reviewer_id,
                "role": role,
                "refuted_within_sla_90m": refuted_within_sla,
                "refuted_at": now.isoformat(),
            },
            status=OutboxEventStatus.PENDING,
        )
        session.add(outbox_event)
        session.commit()

        return {
            "status": "success",
            "ticket_id": str(ticket.id),
            "reviewer_id": reviewer_id,
            "district_code": district_code,
            "action": action,
            "refuted_within_sla_90m": refuted_within_sla,
            "elapsed_minutes": round(elapsed / 60.0, 1),
            "ticket_status": "approved",
            "signed_off_at": now.isoformat(),
        }


def tool_sync_neo4j_nodes(district_code: str, event_id: str, claim_text: str) -> Dict[str, Any]:
    """Executes Cypher batch statements in Neo4j to merge (:District), (:CanonicalEvent), and (:Claim).

    Connects:
        (:CanonicalEvent)-[:AFFECTS]->(:District)
        (:CanonicalEvent)-[:CONTAINS_CLAIM]->(:Claim)
    """
    logger.info("Syncing Neo4j nodes: district=%s, event_id=%s", district_code, event_id)
    cypher = """
    MERGE (d:District {code: $district_code})
    ON CREATE SET d.name = $district_code, d.state = 'Maharashtra'
    MERGE (e:CanonicalEvent {id: $event_id})
    MERGE (c:Claim {text: $claim_text})
    MERGE (e)-[r1:AFFECTS]->(d)
    MERGE (e)-[r2:CONTAINS_CLAIM]->(c)
    SET r1.synced_at = datetime(), r2.synced_at = datetime()
    RETURN d.code AS district_code, e.id AS event_id, c.text AS claim_text
    """
    params = {
        "district_code": district_code,
        "event_id": event_id,
        "claim_text": claim_text,
    }
    try:
        res = Neo4jGraphService.run_query(cypher, params)
        return {
            "status": "success",
            "synced": True,
            "district_code": district_code,
            "event_id": event_id,
            "records_count": len(res) if res else 1,
        }
    except Exception as exc:
        logger.warning("Neo4j node sync warning: %s", exc)
        return {
            "status": "warning",
            "synced": False,
            "error": str(exc),
            "district_code": district_code,
            "event_id": event_id,
        }


def _query_36_districts_from_csv(
    division: Optional[str] = None,
    sort_by: str = "composite_index",
) -> Dict[str, Any]:
    """Fallback: Computes authoritative 100-point composite metrics for all 36 districts from seed CSV datasets."""
    from eureka.scoring.scoring_engine import CompositeScoringEngine
    import csv

    resolved_dir = CompositeScoringEngine.resolve_seed_dir()
    districts_csv = resolved_dir / "districts.csv"

    dist_meta = {}
    if districts_csv.exists():
        with open(districts_csv, mode="r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                try:
                    dist_meta[int(row["district_id"])] = row
                except (ValueError, KeyError):
                    pass

    scored_list = CompositeScoringEngine.compute_district_scores_from_csv()

    div_filter = (division or "").strip().lower()
    div_map = {
        "konkan": ["div-mum", "div-kok", "konkan", "mumbai"],
        "pune": ["div-pun", "pune"],
        "nashik": ["div-nas", "nashik"],
        "sambhajinagar": ["div-aur", "div-sam", "sambhajinagar", "aurangabad", "chhatrapati sambhajinagar"],
        "amravati": ["div-amr", "amravati"],
        "nagpur": ["div-nag", "nagpur"],
    }
    matched_aliases = [div_filter] if div_filter else []
    for d_name, d_codes in div_map.items():
        if div_filter and (div_filter in d_name or any(div_filter in c for c in d_codes)):
            matched_aliases.extend(d_codes)

    from eureka.core.reference_data import DISTRICTS
    ref_map = {d[2].lower(): d for d in DISTRICTS}

    results = []
    for s in scored_list:
        did = int(s["district_id"])
        meta = dist_meta.get(did, {})
        d_div = s.get("division", meta.get("division", ""))
        d_name_en = s.get("district", meta.get("name_en", f"District {did}"))
        ref_row = ref_map.get(d_name_en.lower())
        d_code = ref_row[0] if ref_row else f"MH-{did:02d}"
        d_div_code = ref_row[1] if ref_row else f"DIV-{d_div[:3].upper()}"
        d_name_mr = ref_row[3] if ref_row else meta.get("name_mr", d_name_en)
        try:
            lat = float(meta.get("approx_hq_lat", 19.0))
            lon = float(meta.get("approx_hq_lon", 74.0))
        except (ValueError, TypeError):
            lat, lon = 19.0, 74.0

        if div_filter:
            matches = any(alias in d_div.lower() for alias in matched_aliases) or any(alias in d_name_en.lower() for alias in matched_aliases)
            if not matches:
                continue

        results.append({
            "district_code": d_code,
            "division_code": d_div_code,
            "name_en": d_name_en,
            "name_mr": d_name_mr,
            "display_order": did,
            "centroid": {"lat": lat, "lon": lon},
            "composite_index": s["total_score"],
            "pillars": {
                "response_velocity_sla": s["p1_response_velocity_sla"],
                "evidence_grounding_provenance": s["p2_evidence_grounding"],
                "public_sentiment_risk": s["p3_sentiment_risk"],
            },
            "raw_metrics": {
                "total_releases": s["releases"],
                "net_sentiment": s["net_sentiment"],
                "active_crisis_tickets": max(0, s["crisis_total"] - s["crisis_ok"]),
            },
        })

    if sort_by == "composite_index":
        results.sort(key=lambda x: x["composite_index"], reverse=True)
    elif sort_by == "display_order":
        results.sort(key=lambda x: x["display_order"])
    elif sort_by == "name_en":
        results.sort(key=lambda x: x["name_en"])
    elif sort_by == "response_velocity_sla":
        results.sort(key=lambda x: x["pillars"]["response_velocity_sla"], reverse=True)
    elif sort_by == "evidence_grounding_provenance":
        results.sort(key=lambda x: x["pillars"]["evidence_grounding_provenance"], reverse=True)
    elif sort_by == "public_sentiment_risk":
        results.sort(key=lambda x: x["pillars"]["public_sentiment_risk"], reverse=True)

    for idx, item in enumerate(results, start=1):
        item["rank"] = idx

    state_releases = sum(r["raw_metrics"]["total_releases"] for r in results)
    state_avg_comp = round(sum(r["composite_index"] for r in results) / len(results), 6) if results else 0.0

    return {
        "status": "success",
        "datastore": "CSV Seed Datasets (Verified Offline Fallback)",
        "source_status": "demo",
        "total_districts": len(results),
        "statewide_overview": {
            "total_releases_logged": state_releases,
            "statewide_avg_composite_index": state_avg_comp,
            "top_performing_district": results[0]["name_en"] if results else None,
            "lowest_performing_district": results[-1]["name_en"] if results else None,
        },
        "districts": results,
    }


def tool_query_all_36_districts(
    division: Optional[str] = None,
    include_metrics: bool = True,
    sort_by: str = "composite_index",
) -> Dict[str, Any]:
    """Queries PostgreSQL for all 36 Maharashtra districts and their live 100-Point governance metrics.

    Args:
        division: Optional division filter (e.g. 'Konkan', 'Pune', 'Nashik', 'Chhatrapati Sambhajinagar', 'Amravati', 'Nagpur', or division code like 'DIV-MUM').
        include_metrics: Whether to include live computed governance metrics (Volume, Sentiment, Crisis SLA, Composite Index).
        sort_by: Field to sort by ('composite_index', 'display_order', 'district_code', 'name_en', 'volume', 'sentiment', 'crisis_sla').

    Returns:
        dict: Strict JSON structure with metadata, statewide totals, and the list of district objects.
    """
    logger.info("Querying 36 districts (division=%s, include_metrics=%s)", division, include_metrics)
    try:
        with sync_db_context() as session:
            query = session.query(District).filter(District.is_active == True).order_by(District.display_order)
            districts = query.all()
            if not districts:
                raise ValueError("No districts found in PostgreSQL")

            # If division filter specified, match case-insensitively
            div_filter = (division or "").strip().lower()
            if div_filter:
                div_map = {
                    "konkan": ["div-mum", "div-kok", "konkan", "mumbai"],
                    "pune": ["div-pun", "pune"],
                    "nashik": ["div-nas", "nashik"],
                    "sambhajinagar": ["div-aur", "div-sam", "sambhajinagar", "aurangabad", "chhatrapati sambhajinagar"],
                    "amravati": ["div-amr", "amravati"],
                    "nagpur": ["div-nag", "nagpur"],
                }
                matched_aliases = [div_filter]
                for d_name, d_codes in div_map.items():
                    if div_filter in d_name or any(div_filter in c for c in d_codes):
                        matched_aliases.extend(d_codes)

                districts = [
                    d for d in districts
                    if any(alias in (d.division_code or "").lower() for alias in matched_aliases)
                    or any(alias in (d.name_en or "").lower() for alias in matched_aliases)
                ]

            # Metric aggregation across media_events
            metrics_by_name = {}
            if include_metrics:
                from sqlalchemy import text
                try:
                    agg_query = text("""
                        SELECT 
                            LOWER(district) AS dist_name,
                            COUNT(*) FILTER (WHERE event_type = 'Press Release') AS releases,
                            COUNT(*) FILTER (WHERE event_type = 'Press Release' AND turnaround_time_mins <= 60.0) AS fast_releases,
                            AVG(sentiment_score) AS avg_sentiment,
                            COUNT(*) FILTER (WHERE event_type = 'Fact-Check Ticket') AS total_crisis,
                            COUNT(*) FILTER (WHERE event_type = 'Fact-Check Ticket' AND crisis_resolved = true) AS resolved_crisis,
                            COUNT(*) AS total_records
                        FROM media_events
                        GROUP BY LOWER(district)
                    """)
                    rows = session.execute(agg_query).fetchall()
                    for r in rows:
                        metrics_by_name[r[0]] = {
                            "releases": int(r[1] or 0),
                            "fast_releases": int(r[2] or 0),
                            "avg_sentiment": float(r[3]) if r[3] is not None else None,
                            "total_crisis": int(r[4] or 0),
                            "resolved_crisis": int(r[5] or 0),
                            "total_records": int(r[6] or 0),
                        }
                except Exception as e:
                    raise RuntimeError(f"Could not aggregate media_events: {e}") from e

            # Count active fact check tickets per district
            active_tickets_by_code = {}
            try:
                from eureka.models.entities import FactCheckTicket, CanonicalEvent
                from eureka.models.enums import FactCheckTicketStatus
                tkt_rows = (
                    session.query(CanonicalEvent.district_code, FactCheckTicket.id)
                    .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                    .filter(FactCheckTicket.status.in_([FactCheckTicketStatus.OPEN.value, FactCheckTicketStatus.IN_PROGRESS.value]))
                    .all()
                )
                for d_code, _ in tkt_rows:
                    if d_code:
                        active_tickets_by_code[d_code.upper()] = active_tickets_by_code.get(d_code.upper(), 0) + 1
            except Exception:
                pass

            from eureka.scoring.scoring_engine import CompositeScoringEngine

            results = []
            for d in districts:
                name_key = d.name_en.lower()
                m = metrics_by_name.get(name_key)
                if not m:
                    for k, v in metrics_by_name.items():
                        if k in name_key or name_key in k:
                            m = v
                            break

                releases = m["releases"] if m else 0
                fast_releases = m["fast_releases"] if m else 0
                sentiment = m["avg_sentiment"] if (m and m["avg_sentiment"] is not None) else 0.0
                total_crisis = m["total_crisis"] if m else 0
                resolved_crisis = m["resolved_crisis"] if m else 0
                total_records = m["total_records"] if m else 0

                # Authoritative three-pillar normalized scores [0.0, 1.0]: S = 0.35*P1 + 0.35*P2 + 0.30*P3
                sla_denom = releases + total_crisis
                p1 = round((fast_releases + resolved_crisis) / sla_denom, 6) if sla_denom > 0 else 0.0
                p2 = round(min(1.0, total_records / 300.0), 6) if total_records > 0 else 0.0
                p3 = round(max(0.0, min(1.0, (sentiment + 1.0) / 2.0)), 6)
                scored = CompositeScoringEngine.compute_composite_score(
                    p1, p2, p3, district_code=d.district_code
                )
                active_tkts = active_tickets_by_code.get(d.district_code.upper(), 0)

                results.append({
                    "district_code": d.district_code,
                    "division_code": d.division_code,
                    "name_en": d.name_en,
                    "name_mr": d.name_mr,
                    "display_order": d.display_order,
                    "centroid": {"lat": d.centroid_lat, "lon": d.centroid_lon},
                    "composite_index": scored.total_composite_score,
                    "pillars": {
                        "response_velocity_sla": scored.p1_response_velocity_sla,
                        "evidence_grounding_provenance": scored.p2_evidence_grounding,
                        "public_sentiment_risk": scored.p3_sentiment_risk,
                    },
                    "raw_metrics": {
                        "total_releases": releases,
                        "net_sentiment": round(sentiment, 3),
                        "active_crisis_tickets": active_tkts,
                    },
                })

            # Sorting
            if sort_by == "composite_index":
                results.sort(key=lambda x: x["composite_index"], reverse=True)
            elif sort_by == "display_order":
                results.sort(key=lambda x: x["display_order"])
            elif sort_by == "name_en":
                results.sort(key=lambda x: x["name_en"])
            elif sort_by == "response_velocity_sla":
                results.sort(key=lambda x: x["pillars"]["response_velocity_sla"], reverse=True)
            elif sort_by == "evidence_grounding_provenance":
                results.sort(key=lambda x: x["pillars"]["evidence_grounding_provenance"], reverse=True)
            elif sort_by == "public_sentiment_risk":
                results.sort(key=lambda x: x["pillars"]["public_sentiment_risk"], reverse=True)

            for idx, item in enumerate(results, start=1):
                item["rank"] = idx

            state_releases = sum(r["raw_metrics"]["total_releases"] for r in results)
            state_avg_comp = round(sum(r["composite_index"] for r in results) / len(results), 6) if results else 0.0

            return {
                "status": "success",
                "datastore": "PostgreSQL 16 (savi_master)",
                "source_status": "live",
                "total_districts": len(results),
                "statewide_overview": {
                    "total_releases_logged": state_releases,
                    "statewide_avg_composite_index": state_avg_comp,
                    "top_performing_district": results[0]["name_en"] if results else None,
                    "lowest_performing_district": results[-1]["name_en"] if results else None,
                },
                "districts": results,
            }
    except Exception as db_err:
        logger.warning("Database unavailable (%s). Falling back to CSV seed datasets.", db_err)
        return _query_36_districts_from_csv(division=division, sort_by=sort_by)


# Narrow Agent Allowlist: Only Drafting, Querying & Read/Sync Tools
AGENT_ALLOWLISTED_TOOLS = [
    "tool_translate_and_normalize",
    "tool_stage_dm_rebuttal",
    "tool_sync_neo4j_nodes",
    "tool_query_all_36_districts",
]

AGENT_TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "tool_translate_and_normalize",
            "description": "Translate and normalize regional Indic/Marathi dialects into official Devanagari and English.",
            "parameters": {
                "type": "object",
                "properties": {
                    "raw_text": {"type": "string", "description": "The raw news or incident text."}
                },
                "required": ["raw_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_stage_dm_rebuttal",
            "description": "Stages a factual draft rebuttal in PostgreSQL setting status to pending_review. Consequential sign-off requires human Collector review.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string", "description": "Unique ID of the fact check ticket."},
                    "district_code": {"type": "string", "description": "District code e.g. MH-04."},
                    "draft_text": {"type": "string", "description": "The draft rebuttal text."}
                },
                "required": ["ticket_id", "district_code", "draft_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_sync_neo4j_nodes",
            "description": "Synchronizes District, CanonicalEvent, and Claim nodes in the Neo4j graph.",
            "parameters": {
                "type": "object",
                "properties": {
                    "district_code": {"type": "string", "description": "District code e.g. MH-12."},
                    "event_id": {"type": "string", "description": "Canonical event UUID."},
                    "claim_text": {"type": "string", "description": "Claim or headline text."}
                },
                "required": ["district_code", "event_id", "claim_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_query_all_36_districts",
            "description": "Queries the authoritative PostgreSQL database for all 36 Maharashtra districts, retrieving bilingual metadata, division codes, and live computed 100-point governance metrics.",
            "parameters": {
                "type": "object",
                "properties": {
                    "division": {
                        "type": "string",
                        "description": "Optional division filter (e.g. 'Konkan', 'Pune', 'Nashik', 'Chhatrapati Sambhajinagar', 'Amravati', 'Nagpur').",
                    },
                    "include_metrics": {
                        "type": "boolean",
                        "description": "Whether to calculate and attach live 100-point composite governance metrics.",
                    },
                    "sort_by": {
                        "type": "string",
                        "enum": ["composite_index", "display_order", "name_en", "volume", "sentiment", "crisis_sla"],
                        "description": "Sorting metric for district ranking.",
                    },
                },
            },
        },
    },
]

AGENT_TOOL_MAP = {
    "tool_translate_and_normalize": tool_translate_and_normalize,
    "tool_stage_dm_rebuttal": tool_stage_dm_rebuttal,
    "tool_sync_neo4j_nodes": tool_sync_neo4j_nodes,
    "tool_query_all_36_districts": tool_query_all_36_districts,
}
