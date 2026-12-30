"""Extreme Analytical Copilot Tools for Project EUREKA (Nirdeshak v2).

All 5 tools enforce strict server-side per-district / per-division RBAC before
touching any domain data, failing closed with ``error="PERMISSION_DENIED"`` and
``status="restricted"`` without leaking out-of-scope districts or metrics.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import logging
import math
import re
import socket
from urllib.parse import urlparse
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from eureka.alerts.rules_engine import evaluate_alert_rules
from eureka.api.routers.predictive_router import build_latest_stgnn_inputs
from eureka.core.database import sync_db_context
from eureka.core.neo4j_driver import Neo4jGraphService
from eureka.core.reference_data import BORDERS, DISTRICTS, VALID_DISTRICT_CODES
from eureka.hermes.feedback_loop import _polarity_value, compute_rebuttal_feedback_loop
from eureka.models.enums import CanonicalEventStatus, UserRole, VerificationStatus
from eureka.models.orm import DEMO_ORIGIN, CanonicalEvent, FactCheckTicket
from eureka.processor.onnx_runtime import infer_stgnn_onnx_task
from eureka.processor.stgnn_dataset import MAHARASHTRA_DISTRICTS

if TYPE_CHECKING:
    from eureka.copilot.tools import CopilotPrincipal

logger = logging.getLogger("eureka.copilot.analytical_tools")

_ORIG_STGNN_APPLY_ASYNC = infer_stgnn_onnx_task.apply_async
_ORIG_NEO4J_RUN_QUERY = Neo4jGraphService.run_query
_ORIG_SYNC_DB_CONTEXT = sync_db_context


def _is_uri_reachable(uri: Optional[str], default_host: str, default_port: int, timeout: float = 0.25) -> bool:
    """Fast non-blocking-style TCP probe so offline Redis/Neo4j/Postgres fail in <=0.25s instead of retrying."""
    try:
        parsed = urlparse(str(uri or ""))
        host = parsed.hostname or default_host
        port = parsed.port or default_port
        probe_host = "127.0.0.1" if host == "localhost" else host
        with socket.create_connection((probe_host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _db_available_fast() -> bool:
    """Return True if sync_db_context is mocked/SQLite or Postgres TCP port is reachable."""
    if sync_db_context is not _ORIG_SYNC_DB_CONTEXT:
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
            return _is_uri_reachable(pg_url, "127.0.0.1", 5432, timeout=0.20)
        # Default local Postgres probe when configured via host/port fields
        pg_host = str(cfg.get("POSTGRES_SERVER") or cfg.get("POSTGRES_HOST") or "127.0.0.1")
        pg_port = int(cfg.get("POSTGRES_PORT") or 5432)
        return _is_uri_reachable(f"postgresql://{pg_host}:{pg_port}/", "127.0.0.1", 5432, timeout=0.20)
    except Exception:
        return True

_DISTRICT_META: Dict[str, Dict[str, str]] = {
    code: {"name_en": name_en, "name_mr": name_mr, "division_code": div_code}
    for code, div_code, name_en, name_mr, _former in DISTRICTS
}

_STATIC_NEIGHBORS: Dict[str, List[str]] = {}
for _src, _dst in BORDERS:
    _STATIC_NEIGHBORS.setdefault(_src, [])
    if _dst not in _STATIC_NEIGHBORS[_src]:
        _STATIC_NEIGHBORS[_src].append(_dst)
    _STATIC_NEIGHBORS.setdefault(_dst, [])
    if _src not in _STATIC_NEIGHBORS[_dst]:
        _STATIC_NEIGHBORS[_dst].append(_src)
for _md in MAHARASHTRA_DISTRICTS:
    _c = str(_md.get("code") or "")
    for _nbr in _md.get("neighbors") or []:
        _STATIC_NEIGHBORS.setdefault(_c, [])
        if _nbr not in _STATIC_NEIGHBORS[_c]:
            _STATIC_NEIGHBORS[_c].append(_nbr)

_OPEN_TICKET_STATUSES = {"OPEN", "IN_PROGRESS", "PENDING_REVIEW", "open", "in_progress", "pending_review"}
_REFUTED_TICKET_STATUSES = {"REFUTED", "DISMISSED", "APPROVED", "refuted", "dismissed", "approved"}

_THEME_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under",
    "near", "amid", "after", "before", "about", "across", "district", "maharashtra",
    "government", "official", "report", "news", "update", "alert", "status",
    "आहे", "आणि", "मध्ये", "साठी", "जिल्हा", "जिल्ह्यात", "येथे", "झाले",
    "है", "और", "में", "के", "की", "का", "से", "को", "जिला",
}


def _t():
    """Lazy import of copilot tools helpers to avoid circular imports."""
    from eureka.copilot import tools as _tools_mod
    return _tools_mod


def _h():
    """Lazy import of hybrid_retriever helpers to avoid circular imports."""
    from eureka.copilot import hybrid_retriever as _hr_mod
    return _hr_mod


def _coerce_principal(user_claims: Any) -> Tuple[Optional["CopilotPrincipal"], Optional[str]]:
    """Convert TokenData, dict claims, or CopilotPrincipal into CopilotPrincipal; fail closed."""
    CopilotPrincipal = _t().CopilotPrincipal
    if user_claims is None:
        return None, "Authentication claims are required."
    if isinstance(user_claims, CopilotPrincipal):
        if not (user_claims.role or "").strip():
            return None, "Principal role is missing."
        return user_claims, None
    if isinstance(user_claims, dict):
        role = user_claims.get("role")
        if hasattr(role, "value"):
            role = role.value
        role_str = str(role or "").strip()
        if not role_str:
            return None, "Caller role claim is missing."
        return (
            CopilotPrincipal(
                username=str(user_claims.get("username") or user_claims.get("sub") or "officer"),
                role=role_str,
                district_code=user_claims.get("district_code"),
                division=user_claims.get("division"),
            ),
            None,
        )
    role_attr = getattr(user_claims, "role", None)
    if role_attr is not None:
        role_str = str(role_attr.value if hasattr(role_attr, "value") else role_attr).strip()
        if not role_str:
            return None, "Caller role claim is missing."
        return (
            CopilotPrincipal(
                username=str(getattr(user_claims, "username", None) or "officer"),
                role=role_str,
                district_code=getattr(user_claims, "district_code", None),
                division=getattr(user_claims, "division", None),
            ),
            None,
        )
    return None, "Unsupported user_claims payload."


def _permission_denied(message: str, as_of: str) -> Dict[str, Any]:
    return {
        "error": "PERMISSION_DENIED",
        "status": "restricted",
        "message": message,
        "as_of": as_of,
        "source_status": "unavailable",
    }


def _check_districts_rbac(
    principal: "CopilotPrincipal",
    district_codes: Sequence[str],
) -> Tuple[Optional[List[str]], Optional[Dict[str, Any]]]:
    """Normalize and authorize ALL requested districts before any data access."""
    t_mod = _t()
    h_mod = _h()
    as_of = datetime.now(timezone.utc).isoformat()
    normalized: List[str] = []
    seen: Set[str] = set()
    for raw in district_codes:
        code = t_mod.normalize_district_code(str(raw or ""))
        if not code:
            return None, {
                "error": "INVALID_DISTRICT",
                "status": "invalid",
                "message": f"Invalid or unknown Maharashtra district '{raw}'.",
                "as_of": as_of,
                "source_status": "unavailable",
            }
        err = t_mod.verify_district_authorization(principal, code)
        if err:
            return None, _permission_denied(err, as_of)
        _, allowed_err = h_mod.resolve_allowed_districts(principal, district_code=code)
        if allowed_err:
            return None, _permission_denied(allowed_err, as_of)
        if code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized, None


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _event_timestamp(ev: CanonicalEvent) -> Optional[datetime]:
    return _ensure_utc(ev.first_detected_at or ev.last_updated_at)


def _is_negative_event(ev: CanonicalEvent) -> bool:
    pol = _polarity_value(ev)
    if pol is not None:
        return pol <= -0.15
    return str(ev.sentiment_label or "").strip().lower() == "negative"


def _extract_themes(events: Sequence[CanonicalEvent], top_n: int = 4) -> List[str]:
    dept_counts: Counter[str] = Counter()
    word_counts: Counter[str] = Counter()
    for ev in events:
        dept = str(ev.department_name or "").strip()
        if dept and dept.lower() not in ("general", "unknown", "none"):
            dept_counts[dept] += 1
        title_text = str(ev.title or "")
        for tok in re.findall(r"[\w\u0900-\u097F]{3,}", title_text):
            low = tok.lower()
            if low in _THEME_STOPWORDS or low.startswith("mh"):
                continue
            word_counts[tok] += 1
    themes: List[str] = [name for name, _ in dept_counts.most_common(top_n)]
    if len(themes) < top_n:
        for tok, _ in word_counts.most_common(top_n * 2):
            if tok not in themes and tok.lower() not in {t.lower() for t in themes}:
                themes.append(tok)
            if len(themes) >= top_n:
                break
    return themes


def _fetch_live_stgnn_risk_map(session: Optional[Any]) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """Query live local_onnx STGNN worker (with validated artifact & clean offline fallback)."""
    t_mod = _t()
    risk_map: Dict[str, Dict[str, Any]] = {}
    try:
        is_mocked = infer_stgnn_onnx_task.apply_async != _ORIG_STGNN_APPLY_ASYNC
        broker_ok = True
        if not is_mocked:
            from eureka.core.celery_app import celery_app
            broker_ok = _is_uri_reachable(getattr(celery_app.conf, "broker_url", None), "127.0.0.1", 6379, timeout=0.25)
        if broker_ok:
            features, edge_index, edge_weight = build_latest_stgnn_inputs(session)
            async_res = infer_stgnn_onnx_task.apply_async(
                kwargs={
                    "node_features": features.tolist(),
                    "edge_index": edge_index.tolist(),
                    "edge_weight": edge_weight.tolist(),
                },
                queue="ml_inference",
                retry=False,
            )
            onnx_out = async_res.get(timeout=1.2)
            if isinstance(onnx_out, dict) and isinstance(onnx_out.get("district_risk_matrix"), list):
                for row in onnx_out["district_risk_matrix"]:
                    c = t_mod.normalize_district_code(str(row.get("district_code") or ""))
                    if not c:
                        continue
                    score = round(float(row.get("risk_score", 0.0)), 4)
                    risk_map[c] = {
                        "risk_score": score,
                        "risk_level": "CRITICAL" if score >= 0.75 else ("HIGH" if score >= 0.50 else ("MEDIUM" if score >= 0.25 else "LOW")),
                        "provenance": str(onnx_out.get("provenance") or "local_onnx"),
                        "model": str(onnx_out.get("model") or "stgnn-a3tgcn-onnx"),
                    }
                if risk_map:
                    return risk_map, "local_onnx"
    except Exception as exc:
        logger.debug("STGNN local_onnx worker offline/unavailable: %s", exc)

    artifact = t_mod._validated_forecast_artifact()
    if isinstance(artifact, dict) and isinstance(artifact.get("district_risk_matrix"), list):
        for row in artifact["district_risk_matrix"]:
            c = t_mod.normalize_district_code(str(row.get("district_code") or ""))
            if not c:
                continue
            score = round(float(row.get("risk_score", 0.0)), 4)
            risk_map[c] = {
                "risk_score": score,
                "risk_level": "CRITICAL" if score >= 0.75 else ("HIGH" if score >= 0.50 else ("MEDIUM" if score >= 0.25 else "LOW")),
                "provenance": "validated_forecast_artifact",
                "model": "stgnn-a3tgcn",
            }
        if risk_map:
            return risk_map, "validated_forecast_artifact"

    return {}, "offline_fallback"


def _baseline_district_metrics_map() -> Dict[str, Dict[str, Any]]:
    try:
        res = _t().district_scorecards(include_metrics=True)
        return {
            d["district_code"]: d
            for d in res.get("districts", [])
            if isinstance(d, dict) and d.get("district_code")
        }
    except Exception:
        return {}


def _may_name(event: CanonicalEvent, principal: "CopilotPrincipal") -> bool:
    """Only state administrators see the headline of a story nobody has verified."""
    return principal.role == UserRole.DG_STATE_ADMIN or (
        event.verification_status == VerificationStatus.VERIFIED and event.status == CanonicalEventStatus.APPROVED
    )


def _safe_eval_alerts(session: Any, codes: Sequence[str], lookback_hours: int) -> Dict[str, List[Dict[str, Any]]]:
    t_mod = _t()
    alerts_by_code: Dict[str, List[Dict[str, Any]]] = {c: [] for c in codes}
    try:
        eval_res = evaluate_alert_rules(
            session,
            district_codes=list(codes),
            lookback_hours=min(max(lookback_hours, 1), 168),
        )
        for alert in eval_res.get("alerts", []):
            c = t_mod.normalize_district_code(str(alert.get("district_code") or ""))
            if c in alerts_by_code:
                alerts_by_code[c].append(alert)
    except Exception as exc:
        logger.debug("Alert evaluation fallback: %s", exc)
    return alerts_by_code


# ==============================================================================
# 1. compare_districts
# ==============================================================================

def compare_districts(
    district_codes: Sequence[str],
    window_days: int = 30,
    user_claims: Any = None,
) -> Dict[str, Any]:
    """Side-by-side governed analytical comparison across 2-5 districts."""
    as_of = datetime.now(timezone.utc).isoformat()
    principal, claim_err = _coerce_principal(user_claims)
    if claim_err or principal is None:
        return _permission_denied(claim_err or "Unauthorized.", as_of)

    normalized, rbac_err = _check_districts_rbac(principal, district_codes)
    if rbac_err or normalized is None:
        return rbac_err or _permission_denied("Access denied.", as_of)

    if len(normalized) < 2 or len(normalized) > 5:
        return {
            "error": "INVALID_ARGUMENTS",
            "status": "invalid",
            "message": "compare_districts requires between 2 and 5 unique Maharashtra districts.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    t_mod = _t()
    bounded_days = min(max(int(window_days or 30), 1), 90)
    cutoff = datetime.now(timezone.utc) - timedelta(days=bounded_days)
    baseline_map = _baseline_district_metrics_map()

    events_by_code: Dict[str, List[CanonicalEvent]] = {c: [] for c in normalized}
    open_rumors_by_code: Dict[str, int] = {c: 0 for c in normalized}
    refuted_rumors_by_code: Dict[str, int] = {c: 0 for c in normalized}
    alerts_by_code: Dict[str, List[Dict[str, Any]]] = {c: [] for c in normalized}
    stgnn_map: Dict[str, Dict[str, Any]] = {}
    stgnn_source = "offline_fallback"
    db_status = "live"

    try:
        if not _db_available_fast():
            raise RuntimeError("PostgreSQL unreachable (fast TCP probe)")
        with sync_db_context() as session:
            ev_rows = session.execute(
                select(CanonicalEvent).where(CanonicalEvent.district_code.in_(normalized))
            ).scalars().all()
            for ev in ev_rows:
                c = t_mod.normalize_district_code(str(ev.district_code or ""))
                if c not in events_by_code:
                    continue
                ts = _event_timestamp(ev)
                if ts is None or ts >= cutoff:
                    events_by_code[c].append(ev)

            tkt_rows = session.execute(
                select(FactCheckTicket, CanonicalEvent)
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(CanonicalEvent.district_code.in_(normalized))
            ).all()
            for tkt, ev in tkt_rows:
                c = t_mod.normalize_district_code(str(ev.district_code or ""))
                if c not in open_rumors_by_code:
                    continue
                st = str(getattr(tkt.status, "value", tkt.status) or "").strip()
                if tkt.refuted_at is not None or st in _REFUTED_TICKET_STATUSES:
                    refuted_rumors_by_code[c] += 1
                elif tkt.is_rumor and (st in _OPEN_TICKET_STATUSES or tkt.refuted_at is None):
                    open_rumors_by_code[c] += 1

            alerts_by_code = _safe_eval_alerts(session, normalized, bounded_days * 24)
            stgnn_map, stgnn_source = _fetch_live_stgnn_risk_map(session)
    except Exception as exc:
        logger.warning("compare_districts DB telemetry fallback: %s", exc)
        stgnn_map, stgnn_source = _fetch_live_stgnn_risk_map(None)
        db_status = "demo"

    rows: List[Dict[str, Any]] = []
    for c in normalized:
        base = baseline_map.get(c, {})
        meta = _DISTRICT_META.get(c, {})
        raw = base.get("raw_metrics", {}) if isinstance(base, dict) else {}
        pillars = base.get("pillars", {}) if isinstance(base, dict) else {}
        evs = events_by_code[c]
        pols = [p for p in (_polarity_value(e) for e in evs) if p is not None]
        neg_cnt = sum(1 for e in evs if _is_negative_event(e))

        if evs:
            volume = len(evs)
            mean_pol = round(sum(pols) / len(pols), 4) if pols else None
            neg_ratio = round(neg_cnt / volume, 4) if pols or neg_cnt else None
            themes = _extract_themes(evs, top_n=4)
        elif db_status == "live":
            volume, mean_pol, neg_ratio, themes = 0, None, None, []
        else:
            volume = int(raw.get("total_releases", 0) or 0)
            mean_pol = round(float(raw.get("net_sentiment", 0.0) or 0.0), 4)
            neg_ratio = round(max(0.0, min(1.0, (1.0 - mean_pol) / 2.0)), 4) if volume else 0.0
            themes = []

        open_rumors = open_rumors_by_code[c]
        if db_status != "live":
            open_rumors = int(raw.get("active_crisis_tickets", 0) or 0)
        refuted_rumors = refuted_rumors_by_code[c]
        alerts = alerts_by_code.get(c, [])
        stgnn_info = stgnn_map.get(c)

        rows.append({
            "evidence_id": f"E_{c}",
            "district_code": c,
            "name_en": base.get("name_en") or meta.get("name_en", c),
            "name_mr": base.get("name_mr") or meta.get("name_mr", ""),
            "division_code": base.get("division_code") or meta.get("division_code", ""),
            "rank": base.get("rank"),
            "composite_index": base.get("composite_index"),
            "pillars": pillars,
            "canonical_events_volume": volume,
            "mean_sentiment_polarity": mean_pol,
            "negative_ratio": neg_ratio,
            "active_crisis_alerts": len(alerts),
            "crisis_alert_severities": [str(a.get("severity", "HIGH")) for a in alerts[:5]],
            "stgnn_risk_score": stgnn_info["risk_score"] if stgnn_info else None,
            "stgnn_risk_level": stgnn_info["risk_level"] if stgnn_info else "OFFLINE_FALLBACK",
            "stgnn_provenance": stgnn_info["provenance"] if stgnn_info else stgnn_source,
            "open_rumor_tickets": open_rumors,
            "refuted_rumor_tickets": refuted_rumors,
            "top_recurring_themes": themes,
            "source_table": "canonical_events",
            "source_id": c,
            "source_url": f"/district/{c}",
            "as_of": as_of,
            "source_status": "demo" if base.get("source_status") == "demo" else db_status,
        })

    highest_vol = max(rows, key=lambda r: r["canonical_events_volume"])
    with_sentiment = [r for r in rows if r["mean_sentiment_polarity"] is not None]
    lowest_sent = min(with_sentiment, key=lambda r: r["mean_sentiment_polarity"]) if with_sentiment else None
    highest_alerts = max(rows, key=lambda r: (r["active_crisis_alerts"], r["open_rumor_tickets"]))
    comp_scores = [r["composite_index"] for r in rows if r["composite_index"] is not None]

    return t_mod.build_tool_response({
        "window_days": bounded_days,
        "comparison_count": len(rows),
        "stgnn_source": stgnn_source,
        "districts": rows,
        "comparison_summary": {
            "highest_volume_district": highest_vol["district_code"],
            "lowest_sentiment_district": lowest_sent["district_code"] if lowest_sent else None,
            "highest_crisis_pressure_district": highest_alerts["district_code"],
            "composite_index_spread": round(max(comp_scores) - min(comp_scores), 2) if len(comp_scores) > 1 else None,
        },
        "source_table": "district_metrics",
        "source_id": "+".join(normalized),
        "source_url": "/districts/compare",
    }, status=db_status)


# ==============================================================================
# 2. graph_spillover_analysis
# ==============================================================================

def graph_spillover_analysis(
    district_code: str,
    user_claims: Any = None,
) -> Dict[str, Any]:
    """Trace Neo4j BORDERS neighbors (with static fallback) strictly inside caller RBAC scope."""
    as_of = datetime.now(timezone.utc).isoformat()
    principal, claim_err = _coerce_principal(user_claims)
    if claim_err or principal is None:
        return _permission_denied(claim_err or "Unauthorized.", as_of)

    normalized, rbac_err = _check_districts_rbac(principal, [district_code])
    if rbac_err or not normalized:
        return rbac_err or _permission_denied("Access denied.", as_of)
    t_mod = _t()
    h_mod = _h()
    target_code = normalized[0]

    caller_allowed, scope_err = h_mod.resolve_allowed_districts(principal)
    if scope_err:
        return _permission_denied(scope_err, as_of)
    allowed_set: Set[str] = (
        set(caller_allowed) & VALID_DISTRICT_CODES
        if caller_allowed is not None
        else set(VALID_DISTRICT_CODES)
    )

    graph_source = "reference_data_fallback"
    neighbor_codes: List[str] = []
    try:
        is_neo_mocked = Neo4jGraphService.run_query != _ORIG_NEO4J_RUN_QUERY
        neo_ok = True
        if not is_neo_mocked:
            from eureka.core.config import get_settings
            neo_ok = _is_uri_reachable(getattr(get_settings(), "NEO4J_URI", None), "127.0.0.1", 7687, timeout=0.25)
        if neo_ok:
            cypher = """
            MATCH (d:District {code: $code})-[:BORDERS]-(n:District)
            WHERE n.code IN $allowed_districts AND n.code <> $code
            RETURN DISTINCT n.code AS neighbor_code
            ORDER BY neighbor_code ASC
            """
            neo_rows = Neo4jGraphService.run_query(
                cypher,
                {"code": target_code, "allowed_districts": sorted(allowed_set)},
            )
            for row in neo_rows or []:
                nc = t_mod.normalize_district_code(str(row.get("neighbor_code") or ""))
                if nc and nc != target_code and nc in allowed_set and nc not in neighbor_codes:
                    neighbor_codes.append(nc)
            if neighbor_codes:
                graph_source = "neo4j"
    except Exception as exc:
        logger.debug("Neo4j spillover query offline, using static BORDERS fallback: %s", exc)

    if not neighbor_codes:
        static_candidates = _STATIC_NEIGHBORS.get(target_code) or t_mod._NEIGHBOR_ADJACENCY.get(target_code, [])
        neighbor_codes = [
            nc for nc in static_candidates
            if nc != target_code and nc in allowed_set
        ]

    # Query metrics only for [target_code] + authorized neighbor_codes
    scoped_nodes = [target_code] + neighbor_codes
    events_by_code: Dict[str, List[CanonicalEvent]] = {c: [] for c in scoped_nodes}
    open_rumors_by_code: Dict[str, int] = {c: 0 for c in scoped_nodes}
    baseline_map = _baseline_district_metrics_map()
    db_status = "live"

    try:
        if not _db_available_fast():
            raise RuntimeError("PostgreSQL unreachable (fast TCP probe)")
        cutoff = datetime.now(timezone.utc) - timedelta(days=14)
        with sync_db_context() as session:
            ev_rows = session.execute(
                select(CanonicalEvent).where(CanonicalEvent.district_code.in_(scoped_nodes))
            ).scalars().all()
            for ev in ev_rows:
                c = t_mod.normalize_district_code(str(ev.district_code or ""))
                if c in events_by_code:
                    ts = _event_timestamp(ev)
                    if ts is None or ts >= cutoff:
                        events_by_code[c].append(ev)

            tkt_rows = session.execute(
                select(FactCheckTicket, CanonicalEvent)
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(
                    CanonicalEvent.district_code.in_(scoped_nodes),
                    FactCheckTicket.is_rumor.is_(True),
                    FactCheckTicket.refuted_at.is_(None),
                )
            ).all()
            for _tkt, ev in tkt_rows:
                c = t_mod.normalize_district_code(str(ev.district_code or ""))
                if c in open_rumors_by_code:
                    open_rumors_by_code[c] += 1
    except Exception as exc:
        logger.debug("Spillover DB telemetry fallback: %s", exc)
        db_status = "demo"

    neighbor_details: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for nc in neighbor_codes:
        evs = events_by_code.get(nc, [])
        base = baseline_map.get(nc, {})
        raw = base.get("raw_metrics", {}) if isinstance(base, dict) else {}
        pols = [p for p in (_polarity_value(e) for e in evs) if p is not None]
        neg_cnt = sum(1 for e in evs if _is_negative_event(e))
        has_sentiment = bool(pols or neg_cnt)
        if evs:
            neg_ratio = neg_cnt / len(evs)
            mean_pol = sum(pols) / len(pols) if pols else 0.0
            vol = len(evs)
        elif db_status == "live":
            vol, mean_pol, neg_ratio = 0, 0.0, 0.0
        else:
            vol = int(raw.get("total_releases", 0) or 0)
            mean_pol = float(raw.get("net_sentiment", 0.0) or 0.0)
            neg_ratio = max(0.0, min(1.0, (1.0 - mean_pol) / 2.0)) if vol else 0.0
            has_sentiment = bool(vol)
        rumors = open_rumors_by_code.get(nc, 0)
        if db_status != "live":
            rumors = int(raw.get("active_crisis_tickets", 0) or 0)
        if has_sentiment or rumors:
            contagion_score = round(min(1.0, 0.55 * neg_ratio + 0.30 * min(1.0, rumors / 3.0) + 0.15 * max(0.0, -mean_pol)), 4)
            tier = "HIGH" if contagion_score >= 0.55 else ("MODERATE" if contagion_score >= 0.30 else "LOW")
        else:
            contagion_score, tier = None, "NOT_AVAILABLE"
        meta = _DISTRICT_META.get(nc, {})
        n_name = base.get("name_en") or meta.get("name_en", nc)
        neighbor_details.append({
            "district_code": nc,
            "district_name": n_name,
            "event_volume_14d": vol,
            "mean_sentiment_polarity": round(mean_pol, 4) if has_sentiment else None,
            "negative_ratio": round(neg_ratio, 4) if has_sentiment else None,
            "open_rumor_tickets": rumors,
            "contagion_risk_score": contagion_score,
            "risk_tier": tier,
        })
        edges.append({
            "from": target_code,
            "to": nc,
            "relation": "BORDERS",
            "contagion_risk_score": contagion_score,
            "risk_tier": tier,
        })

    assessed = sorted(
        (n for n in neighbor_details if n["contagion_risk_score"] is not None),
        key=lambda n: n["contagion_risk_score"],
        reverse=True,
    )
    neighbor_details = assessed + [n for n in neighbor_details if n["contagion_risk_score"] is None]
    spillover_index = round(sum(n["contagion_risk_score"] for n in assessed) / len(assessed), 4) if assessed else None
    if spillover_index is None:
        overall_tier = "NOT_AVAILABLE"
    else:
        overall_tier = "HIGH" if spillover_index >= 0.55 else ("MODERATE" if spillover_index >= 0.30 else "LOW")
    target_name = _DISTRICT_META.get(target_code, {}).get("name_en", target_code)

    return t_mod.build_tool_response({
        "evidence_id": f"E_spillover_{target_code}",
        "district_code": target_code,
        "district_name": target_name,
        "graph_source": graph_source,
        "authorized_neighbor_count": len(neighbor_details),
        "spillover_risk_index": spillover_index,
        "risk_tier": overall_tier,
        "scope_enforcement": "RBAC_STRICT",
        "neighbors": neighbor_details,
        "edges": edges,
        "top_contagion_corridors": [
            f"{target_code} <-> {n['district_code']} ({n['district_name']}, risk={n['contagion_risk_score']})"
            for n in assessed[:3]
        ],
        "source_table": "district_boundaries",
        "source_id": target_code,
        "source_url": f"/district/{target_code}/neighbors",
    }, status=db_status)


# ==============================================================================
# 3. temporal_anomaly_drilldown
# ==============================================================================

def temporal_anomaly_drilldown(
    district_code: str,
    window_days: int = 14,
    user_claims: Any = None,
) -> Dict[str, Any]:
    """Identify peak negative-sentiment inflection days, alert triggers, and driving headlines."""
    as_of = datetime.now(timezone.utc).isoformat()
    principal, claim_err = _coerce_principal(user_claims)
    if claim_err or principal is None:
        return _permission_denied(claim_err or "Unauthorized.", as_of)

    normalized, rbac_err = _check_districts_rbac(principal, [district_code])
    if rbac_err or not normalized:
        return rbac_err or _permission_denied("Access denied.", as_of)
    t_mod = _t()
    target_code = normalized[0]

    bounded_days = min(max(int(window_days or 14), 1), 90)
    cutoff = datetime.now(timezone.utc) - timedelta(days=bounded_days)
    db_status = "live"
    events: List[CanonicalEvent] = []
    alerts: List[Dict[str, Any]] = []

    try:
        if not _db_available_fast():
            raise RuntimeError("PostgreSQL unreachable (fast TCP probe)")
        with sync_db_context() as session:
            ev_rows = session.execute(
                select(CanonicalEvent).where(CanonicalEvent.district_code == target_code)
            ).scalars().all()
            for ev in ev_rows:
                ts = _event_timestamp(ev)
                if ts is None or ts >= cutoff:
                    events.append(ev)
            alerts = _safe_eval_alerts(session, [target_code], bounded_days * 24).get(target_code, [])
    except Exception as exc:
        logger.warning("temporal_anomaly_drilldown DB fallback: %s", exc)
        db_status = "demo"

    daily_buckets: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        ts = _event_timestamp(ev) or datetime.now(timezone.utc)
        day_key = ts.astimezone(t_mod.IST).strftime("%Y-%m-%d")
        bucket = daily_buckets.setdefault(
            day_key,
            {"date": day_key, "event_count": 0, "negative_count": 0, "polarities": [], "events": []},
        )
        bucket["event_count"] += 1
        pol = _polarity_value(ev)
        if pol is not None:
            bucket["polarities"].append(pol)
        if _is_negative_event(ev):
            bucket["negative_count"] += 1
        bucket["events"].append(ev)

    daily_series: List[Dict[str, Any]] = []
    for day_key in sorted(daily_buckets.keys()):
        b = daily_buckets[day_key]
        cnt = b["event_count"]
        neg_ratio = round(b["negative_count"] / cnt, 4) if cnt else 0.0
        mean_pol = round(sum(b["polarities"]) / len(b["polarities"]), 4) if b["polarities"] else 0.0
        daily_series.append({
            "date": day_key,
            "event_count": cnt,
            "negative_count": b["negative_count"],
            "negative_ratio": neg_ratio,
            "mean_sentiment": mean_pol,
            "top_headline": next((str(e.title) for e in b["events"] if _may_name(e, principal)), ""),
        })

    ratios = [d["negative_ratio"] for d in daily_series]
    mean_r = sum(ratios) / len(ratios) if ratios else 0.0
    var_r = sum((r - mean_r) ** 2 for r in ratios) / len(ratios) if ratios else 0.0
    std_r = math.sqrt(var_r)

    inflection_days: List[Dict[str, Any]] = []
    for d in daily_series:
        z_score = round((d["negative_ratio"] - mean_r) / std_r, 2) if std_r > 1e-6 else 0.0
        severity_score = round(d["negative_ratio"] * (1.0 + math.log1p(d["negative_count"])), 4)
        if d["negative_count"] > 0 and (z_score >= 0.75 or d["negative_ratio"] >= 0.5):
            inflection_days.append({
                "date": d["date"],
                "negative_ratio": d["negative_ratio"],
                "negative_count": d["negative_count"],
                "event_count": d["event_count"],
                "mean_sentiment": d["mean_sentiment"],
                "z_score": z_score,
                "severity_score": severity_score,
                "top_headline": d["top_headline"],
            })
    inflection_days.sort(key=lambda r: (r["severity_score"], r["negative_count"]), reverse=True)
    if not inflection_days and daily_series:
        peak = max(daily_series, key=lambda d: (d["negative_ratio"], d["negative_count"]))
        inflection_days.append({**peak, "z_score": 0.0, "severity_score": peak["negative_ratio"]})

    negative_events = sorted(
        [e for e in events if _is_negative_event(e)] or events,
        key=lambda e: (_polarity_value(e) if _polarity_value(e) is not None else 0.0),
    )
    driving_headlines = [
        {
            "event_id": str(ev.id),
            "title": str(ev.title or ""),
            "department_name": str(ev.department_name or ""),
            "sentiment_label": str(ev.sentiment_label or ""),
            "sentiment_score": _polarity_value(ev),
            "detected_at": (_event_timestamp(ev) or datetime.now(timezone.utc)).isoformat(),
        }
        for ev in [e for e in negative_events if _may_name(e, principal)][:8]
    ]

    target_name = _DISTRICT_META.get(target_code, {}).get("name_en", target_code)
    return t_mod.build_tool_response({
        "evidence_id": f"E_anomaly_{target_code}",
        "district_code": target_code,
        "district_name": target_name,
        "window_days": bounded_days,
        "total_events": len(events),
        "baseline_negative_ratio": round(mean_r, 4),
        "peak_inflection_days": inflection_days[:5],
        "daily_series": daily_series,
        "crisis_alert_triggers": alerts,
        "driving_headlines": driving_headlines,
        "source_table": "canonical_events",
        "source_id": target_code,
        "source_url": f"/district/{target_code}",
    }, status=db_status)


# ==============================================================================
# 4. rebuttal_impact_audit
# ==============================================================================

def rebuttal_impact_audit(
    district_code: Optional[str] = None,
    user_claims: Any = None,
) -> Dict[str, Any]:
    """Audit 24h & 72h post-rebuttal sentiment deltas and 90-minute SLA adherence."""
    as_of = datetime.now(timezone.utc).isoformat()
    principal, claim_err = _coerce_principal(user_claims)
    if claim_err or principal is None:
        return _permission_denied(claim_err or "Unauthorized.", as_of)

    t_mod = _t()
    h_mod = _h()
    allowed_districts, auth_err = h_mod.resolve_allowed_districts(principal, district_code=district_code)
    if auth_err:
        return _permission_denied(auth_err, as_of)

    norm_req = t_mod.normalize_district_code(district_code) if district_code else None
    db_status = "live"
    feedback_res: Dict[str, Any] = {
        "total": 0,
        "summary": {"improved": 0, "stable": 0, "deteriorated": 0, "insufficient_data": 0},
        "items": [],
    }
    total_tickets = 0
    refuted_count = 0
    open_count = 0
    sla_met_count = 0
    sla_breached_count = 0

    try:
        if not _db_available_fast():
            raise RuntimeError("PostgreSQL unreachable (fast TCP probe)")
        with sync_db_context() as session:
            feedback_res = compute_rebuttal_feedback_loop(
                session,
                district_codes=allowed_districts,
                page=1,
                page_size=100,
            )
            tkt_stmt = select(FactCheckTicket, CanonicalEvent).join(
                CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id
            )
            if allowed_districts is not None:
                tkt_stmt = tkt_stmt.where(CanonicalEvent.district_code.in_(allowed_districts))
            now_utc = datetime.now(timezone.utc)
            for tkt, _ev in session.execute(tkt_stmt).all():
                total_tickets += 1
                if tkt.refuted_at is not None:
                    refuted_count += 1
                    if tkt.refuted_within_sla_90m:
                        sla_met_count += 1
                    else:
                        sla_breached_count += 1
                else:
                    open_count += 1
                    ev_ts = _ensure_utc(tkt.event_timestamp)
                    if ev_ts and (now_utc - ev_ts).total_seconds() > 5400:
                        sla_breached_count += 1
    except Exception as exc:
        logger.warning("rebuttal_impact_audit DB fallback: %s", exc)
        db_status = "demo"

    items = feedback_res.get("items", [])
    deltas_24h = [
        float(it["window_24h"]["sentiment_delta"])
        for it in items
        if isinstance(it.get("window_24h"), dict) and it["window_24h"].get("sentiment_delta") is not None
    ]
    deltas_72h = [
        float(it["window_72h"]["sentiment_delta"])
        for it in items
        if isinstance(it.get("window_72h"), dict) and it["window_72h"].get("sentiment_delta") is not None
    ]
    avg_24h = round(sum(deltas_24h) / len(deltas_24h), 4) if deltas_24h else None
    avg_72h = round(sum(deltas_72h) / len(deltas_72h), 4) if deltas_72h else None
    sla_denom = sla_met_count + sla_breached_count
    sla_pct = round((sla_met_count / sla_denom) * 100.0, 2) if sla_denom > 0 else None

    scope_label = norm_req or principal.division or t_mod.normalize_district_code(principal.district_code or "") or "Statewide"
    return t_mod.build_tool_response({
        "evidence_id": f"E_rebuttal_{norm_req or 'scope'}",
        "scope": scope_label,
        "district_code": norm_req,
        "sla_adherence": {
            "total_tickets": total_tickets,
            "refuted_tickets": refuted_count,
            "open_tickets": open_count,
            "sla_met_count": sla_met_count,
            "sla_breached_count": sla_breached_count,
            "sla_adherence_pct": sla_pct,
        },
        "feedback_summary": feedback_res.get("summary", {}),
        "total_refuted_audited": feedback_res.get("total", len(items)),
        "avg_delta_24h": avg_24h,
        "avg_delta_72h": avg_72h,
        "tickets_audited": items[:25],
        "source_table": "fact_check_tickets",
        "source_id": norm_req or scope_label,
        "source_url": f"/district/{norm_req}/fact-check" if norm_req else "/fact-check",
    }, status=db_status)


# ==============================================================================
# 5. scheme_grievance_matrix
# ==============================================================================

# Python's \w excludes combining marks. Keep them inside words but allow दंड (। and ॥).
_WORD = r"[\w\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962-\u0963]"


def _scheme_aliases(names: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!{_WORD})(?:{names})(?!{_WORD})", re.I)


_SCHEME_ALIASES = {
    "Crop insurance": _scheme_aliases(
        r"kharif[\s-]+crop[\s-]+insurance|crop[\s-]+insurance|pmfby|"
        r"खरी[पफ]\s+(?:पीक\s+विमा|फसल\s+बीमा)|पीक\s+विमा|फसल\s+बीमा"
    ),
    "PM-KISAN": _scheme_aliases(r"pm[\s‐‑‒–—−-]*kisan|पी\s*एम[\s‐‑‒–—−-]*किसान|किसान\s+सम्मान\s+निधि"),
    "Jal Jeevan Mission": _scheme_aliases(r"jal[\s‐‑‒–—−-]+jeevan(?:\s+mission)?|जल\s+जीवन(?:\s+मिशन)?|jjm"),
}


def _scheme_topic(topic: str) -> tuple[re.Pattern[str] | None, str]:
    names = [name for name, pattern in _SCHEME_ALIASES.items() if pattern.search(topic)]
    if not names:
        return None, topic
    if len(names) == 1:
        return _SCHEME_ALIASES[names[0]], topic
    # The matrix counts a record once, even when it mentions multiple schemes.
    union = "|".join(_SCHEME_ALIASES[name].pattern for name in names)
    return re.compile(union, re.I), "Any of " + ", ".join(names) + " (combined)"


def scheme_topic_pattern(topic: str) -> re.Pattern[str] | None:
    return _scheme_topic(topic)[0]


def matching_scheme_hits(hits, pattern, allowed_codes):
    matches = []
    for hit in hits:
        if _t().normalize_district_code(str(hit.get("district_code") or "")) not in allowed_codes:
            continue
        if pattern is None:
            matches.append(hit)
            continue
        snippet = str(hit.get("snippet") or "")
        text = str(hit.get("text") or "").strip() or snippet
        title = str(hit.get("title") or "")
        # A display excerpt can omit the scheme or truncate a longer word.
        for source in (text, title):
            source = " ".join(source.split())
            match = pattern.search(source)
            if match:
                start = max(0, match.start() - 60)
                end = start + 280
                excerpt = ("..." if start else "") + source[start:end] + ("..." if end < len(source) else "")
                matches.append({**hit, "snippet": excerpt})
                break
    return matches


def scheme_grievance_matrix(
    topic: str,
    district_codes: Optional[Sequence[str]] = None,
    user_claims: Any = None,
) -> Dict[str, Any]:
    """Cross-tabulate a policy/scheme topic across authorized districts via 3-way hybrid_retrieve + canonical_events."""
    as_of = datetime.now(timezone.utc).isoformat()
    principal, claim_err = _coerce_principal(user_claims)
    if claim_err or principal is None:
        return _permission_denied(claim_err or "Unauthorized.", as_of)

    clean_topic = (topic or "").strip()
    if not clean_topic:
        return {
            "error": "INVALID_ARGUMENTS",
            "status": "invalid",
            "message": "A policy or scheme topic is required.",
            "as_of": as_of,
            "source_status": "unavailable",
        }

    t_mod = _t()
    h_mod = _h()
    if district_codes:
        target_codes, rbac_err = _check_districts_rbac(principal, district_codes)
        if rbac_err or target_codes is None:
            return rbac_err or _permission_denied("Access denied.", as_of)
    else:
        caller_allowed, auth_err = h_mod.resolve_allowed_districts(principal)
        if auth_err:
            return _permission_denied(auth_err, as_of)
        target_codes = (
            list(caller_allowed)
            if caller_allowed is not None
            else [d[0] for d in DISTRICTS]
        )

    keywords = [kw.lower() for kw in h_mod.extract_query_keywords(clean_topic) if len(kw) > 1]
    pattern, topic_label = _scheme_topic(clean_topic)

    def matches_topic(*fields: Optional[str]) -> bool:
        if pattern:
            return any(pattern.search(field or "") for field in fields)
        blob = " ".join(field or "" for field in fields).lower()
        return not keywords or any(kw in blob for kw in keywords)

    single_req = target_codes[0] if len(target_codes) == 1 else None
    hybrid_res = h_mod.hybrid_retrieve(
        principal,
        clean_topic,
        district_code=single_req,
        limit=25,
        use_celery_reranker=False,
    )
    if isinstance(hybrid_res, dict) and hybrid_res.get("error") == "PERMISSION_DENIED":
        return _permission_denied(str(hybrid_res.get("message") or "Access denied."), as_of)

    hits = (hybrid_res.get("hits") or []) if isinstance(hybrid_res, dict) else []
    hits = matching_scheme_hits(hits, pattern, target_codes)
    hits_by_code: Dict[str, List[Dict[str, Any]]] = {c: [] for c in target_codes}
    for hit in hits:
        hc = t_mod.normalize_district_code(str(hit.get("district_code") or ""))
        if hc in hits_by_code:
            hits_by_code[hc].append(hit)

    events_by_code: Dict[str, List[CanonicalEvent]] = {c: [] for c in target_codes}
    open_rumors_by_code: Dict[str, int] = {c: 0 for c in target_codes}
    db_status = "live"
    try:
        if not _db_available_fast():
            raise RuntimeError("PostgreSQL unreachable (fast TCP probe)")
        with sync_db_context() as session:
            ev_rows = session.execute(
                select(CanonicalEvent).where(CanonicalEvent.district_code.in_(target_codes))
            ).scalars().all()
            for ev in ev_rows:
                c = t_mod.normalize_district_code(str(ev.district_code or ""))
                if c not in events_by_code:
                    continue
                if matches_topic(ev.title, ev.summary, ev.department_name):
                    events_by_code[c].append(ev)

            tkt_rows = session.execute(
                select(FactCheckTicket, CanonicalEvent)
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(
                    CanonicalEvent.district_code.in_(target_codes),
                    FactCheckTicket.is_rumor.is_(True),
                    FactCheckTicket.refuted_at.is_(None),
                    FactCheckTicket.origin.is_distinct_from(DEMO_ORIGIN),
                )
            ).all()
            for tkt, ev in tkt_rows:
                c = t_mod.normalize_district_code(str(ev.district_code or ""))
                if c not in open_rumors_by_code:
                    continue
                if matches_topic(tkt.claim_text, ev.title, ev.summary):
                    open_rumors_by_code[c] += 1
    except Exception as exc:
        logger.warning("scheme_grievance_matrix DB fallback: %s", exc)
        events_by_code = {c: [] for c in target_codes}
        open_rumors_by_code = {c: 0 for c in target_codes}
        db_status = "unavailable"

    matrix_rows: List[Dict[str, Any]] = []
    for c in target_codes:
        evs = events_by_code[c]
        d_hits = hits_by_code[c]
        pols = [p for p in (_polarity_value(e) for e in evs) if p is not None]
        neg_cnt = sum(1 for e in evs if _is_negative_event(e))
        ev_cnt = len(evs)
        neg_ratio = round(neg_cnt / ev_cnt, 4) if ev_cnt else None
        mean_pol = round(sum(pols) / len(pols), 4) if pols else None
        if (district_codes and pattern is None) or ev_cnt > 0 or len(d_hits) > 0 or open_rumors_by_code[c] > 0:
            matrix_rows.append({
                "district_code": c,
                "district_name": _DISTRICT_META.get(c, {}).get("name_en", c),
                "matching_events": ev_cnt,
                "negative_events": neg_cnt,
                "negative_ratio": neg_ratio,
                "mean_sentiment": mean_pol,
                "open_rumor_tickets": open_rumors_by_code[c],
                "hybrid_hit_count": len(d_hits),
                "top_snippet": d_hits[0].get("snippet") if d_hits else next((e.title for e in evs if _may_name(e, principal)), ""),
            })

    matrix_rows.sort(key=lambda r: (r["matching_events"] + r["hybrid_hit_count"], r["negative_events"]), reverse=True)
    return t_mod.build_tool_response({
        "evidence_id": f"E_matrix_{abs(hash(clean_topic)) % 100000}",
        "topic": topic_label,
        "keywords": keywords,
        "district_count": len(matrix_rows),
        "total_matching_events": sum(r["matching_events"] for r in matrix_rows),
        "hybrid_provenance": hybrid_res.get("provenance", "rrf_fallback") if isinstance(hybrid_res, dict) else "unavailable",
        "channel_counts": hybrid_res.get("channel_counts", {}) if isinstance(hybrid_res, dict) else {},
        "matrix": matrix_rows[:36],
        "hits": hits[:15],
        "source_table": "canonical_events",
        "source_id": clean_topic[:40],
        "source_url": "/retrieval/matrix",
    }, status=db_status)


# ==============================================================================
# Pydantic Wrappers for COPILOT_TOOLS_MAP Dispatch
# ==============================================================================

class ExtremeCompareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_codes: List[str] = Field(min_length=2, max_length=5)
    window_days: int = Field(default=30, ge=1, le=90)


class GraphSpilloverArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str


class TemporalAnomalyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: str
    window_days: int = Field(default=14, ge=1, le=90)


class RebuttalImpactAuditArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    district_code: Optional[str] = Field(default=None)


class SchemeGrievanceMatrixArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str
    district_codes: Optional[List[str]] = Field(default=None)


def tool_extreme_compare_districts(principal: "CopilotPrincipal", args: ExtremeCompareArgs) -> Dict[str, Any]:
    return compare_districts(args.district_codes, window_days=args.window_days, user_claims=principal)


def tool_graph_spillover_analysis(principal: "CopilotPrincipal", args: GraphSpilloverArgs) -> Dict[str, Any]:
    return graph_spillover_analysis(args.district_code, user_claims=principal)


def tool_temporal_anomaly_drilldown(principal: "CopilotPrincipal", args: TemporalAnomalyArgs) -> Dict[str, Any]:
    return temporal_anomaly_drilldown(args.district_code, window_days=args.window_days, user_claims=principal)


def tool_rebuttal_impact_audit(principal: "CopilotPrincipal", args: RebuttalImpactAuditArgs) -> Dict[str, Any]:
    return rebuttal_impact_audit(args.district_code, user_claims=principal)


def tool_scheme_grievance_matrix(principal: "CopilotPrincipal", args: SchemeGrievanceMatrixArgs) -> Dict[str, Any]:
    return scheme_grievance_matrix(args.topic, district_codes=args.district_codes, user_claims=principal)
