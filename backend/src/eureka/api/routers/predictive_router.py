"""FastAPI router for live RBAC-scoped 36-district STGNN ONNX forecasts."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Generator, List, Optional, Tuple

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.api.auth import (
    TokenData,
    enforce_district_scope,
    require_roles,
    resolve_division_district_codes,
)
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import (
    BORDERS,
    DISTRICTS,
    EXPECTED_DISTRICT_COUNT,
    REVENUE_DIVISIONS,
)
from eureka.models.enums import UserRole
from eureka.models.orm import DEMO_ORIGIN, CanonicalEvent, FactCheckTicket, PillarScoreSnapshot
from eureka.processor.onnx_runtime import infer_stgnn_onnx_task
from eureka.processor.stgnn_dataset import build_static_district_edge_index

router = APIRouter(prefix="/api/v1/predictive", tags=["Predictive STGNN"])
logger = logging.getLogger(__name__)

_REV_DIVISION_BY_CODE: Dict[str, str] = {
    code: rev_name
    for rev_name, codes in REVENUE_DIVISIONS.items()
    for code in codes
}
_CANONICAL_NAME_BY_CODE: Dict[str, str] = {d[0]: d[2] for d in DISTRICTS}
_CODE_TO_INDEX: Dict[str, int] = {d[0]: idx for idx, d in enumerate(DISTRICTS)}
_NEIGHBOR_ADJACENCY: Dict[str, List[str]] = {}
for _src_code, _dst_code in BORDERS:
    _NEIGHBOR_ADJACENCY.setdefault(_src_code, [])
    if _dst_code not in _NEIGHBOR_ADJACENCY[_src_code]:
        _NEIGHBOR_ADJACENCY[_src_code].append(_dst_code)
    _NEIGHBOR_ADJACENCY.setdefault(_dst_code, [])
    if _src_code not in _NEIGHBOR_ADJACENCY[_dst_code]:
        _NEIGHBOR_ADJACENCY[_dst_code].append(_src_code)


def get_db() -> Generator[Optional[Session], None, None]:
    """Yield a sync DB session when available, or None if DB is offline (overridable in tests)."""
    try:
        ctx = sync_db_context()
        session = ctx.__enter__()
    except Exception as exc:
        logger.warning("STGNN endpoint could not open DB session; forecast will be unavailable: %s", exc)
        yield None
        return

    try:
        yield session
    except Exception:
        ctx.__exit__(None, None, None)
        raise
    else:
        ctx.__exit__(None, None, None)


def _resolve_scoped_districts(user: TokenData, requested_district: Optional[str]) -> List[str]:
    if requested_district:
        return [enforce_district_scope(user, requested_district)]
    if user.role == UserRole.DG_STATE_ADMIN:
        return [d[0] for d in DISTRICTS]
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        if not user.district_code:
            raise HTTPException(status_code=403, detail="District-scoped role is missing its district claim.")
        return [enforce_district_scope(user, user.district_code)]
    if user.role == UserRole.DIVISION_HEAD:
        codes = resolve_division_district_codes(user.division)
        if not codes:
            raise HTTPException(status_code=403, detail="Division-scoped role is missing a valid division claim.")
        return codes
    raise HTTPException(status_code=403, detail="Role is not authorized for predictive forecasts.")


def build_latest_stgnn_inputs(
    session: Optional[Session],
    *,
    periods: int = 12,
    bucket_hours: int = 6,
    now: Optional[datetime] = None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build the latest (36, 3, 12) district feature tensor and static spatial graph."""
    edge_index, edge_weight = build_static_district_edge_index()
    features = np.zeros((EXPECTED_DISTRICT_COUNT, 3, periods), dtype=np.float32)

    if session is None:
        return features, edge_index, edge_weight

    end_time = now or datetime.now(timezone.utc)
    if end_time.tzinfo is None:
        end_time = end_time.replace(tzinfo=timezone.utc)
    else:
        end_time = end_time.astimezone(timezone.utc)

    bucket_seconds = bucket_hours * 3600
    latest_bucket = int(end_time.timestamp()) // bucket_seconds
    first_bucket = latest_bucket - periods + 1
    cutoff = datetime.fromtimestamp(first_bucket * bucket_seconds, timezone.utc)
    query_end = end_time + timedelta(seconds=1)

    def bucket_for(ts: datetime) -> int:
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return int(ts.timestamp()) // bucket_seconds

    def sentiment_val(label: Optional[str], score: Optional[float]) -> float:
        if score is not None:
            return float(np.clip(score, -1.0, 1.0))
        norm = (label or "").strip().casefold()
        return 1.0 if norm == "positive" else -1.0 if norm == "negative" else 0.0

    event_counts: Dict[Tuple[int, int], float] = {}
    event_sentiments: Dict[Tuple[int, int], List[float]] = {}
    rumor_counts: Dict[Tuple[int, int], float] = {}
    pillar_sentiments: Dict[Tuple[int, int], List[float]] = {}

    try:
        events = session.execute(
            select(
                CanonicalEvent.district_code,
                CanonicalEvent.first_detected_at,
                CanonicalEvent.sentiment_label,
                CanonicalEvent.sentiment_score,
            ).where(
                CanonicalEvent.first_detected_at >= cutoff,
                CanonicalEvent.first_detected_at <= query_end,
            )
        ).all()
        for code, ts, label, score in events:
            idx = _CODE_TO_INDEX.get(str(code or "").strip().upper())
            if idx is None or ts is None:
                continue
            b = bucket_for(ts)
            if first_bucket <= b <= latest_bucket:
                key = (b, idx)
                event_counts[key] = event_counts.get(key, 0.0) + 1.0
                event_sentiments.setdefault(key, []).append(sentiment_val(label, score))
    except Exception as exc:
        logger.warning("STGNN CanonicalEvent feature query skipped: %s", exc)

    try:
        tickets = session.execute(
            select(
                CanonicalEvent.district_code,
                FactCheckTicket.event_timestamp,
                FactCheckTicket.is_rumor,
                FactCheckTicket.refuted_at,
            )
            .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
            .where(
                FactCheckTicket.event_timestamp >= cutoff,
                FactCheckTicket.event_timestamp <= query_end,
                FactCheckTicket.origin.is_distinct_from(DEMO_ORIGIN),
            )
        ).all()
        for code, ts, is_rumor, refuted_at in tickets:
            idx = _CODE_TO_INDEX.get(str(code or "").strip().upper())
            if idx is None or ts is None or not is_rumor or refuted_at is not None:
                continue
            b = bucket_for(ts)
            if first_bucket <= b <= latest_bucket:
                key = (b, idx)
                rumor_counts[key] = rumor_counts.get(key, 0.0) + 1.0
    except Exception as exc:
        logger.warning("STGNN FactCheckTicket feature query skipped: %s", exc)

    try:
        pillars = session.execute(
            select(
                PillarScoreSnapshot.district_id,
                PillarScoreSnapshot.window_start,
                PillarScoreSnapshot.sentiment_score,
            ).where(
                PillarScoreSnapshot.window_start >= cutoff,
                PillarScoreSnapshot.window_start <= query_end,
            )
        ).all()
        for district_id, ts, score in pillars:
            if district_id is None or ts is None:
                continue
            idx = int(district_id) - 1
            if not (0 <= idx < EXPECTED_DISTRICT_COUNT):
                continue
            b = bucket_for(ts)
            if first_bucket <= b <= latest_bucket and score is not None:
                key = (b, idx)
                pillar_sentiments.setdefault(key, []).append(float(np.clip((float(score) / 12.5) - 1.0, -1.0, 1.0)))
    except Exception as exc:
        logger.warning("STGNN PillarScoreSnapshot feature query skipped: %s", exc)

    for step, b in enumerate(range(first_bucket, latest_bucket + 1)):
        for idx in range(EXPECTED_DISTRICT_COUNT):
            key = (b, idx)
            features[idx, 0, step] = event_counts.get(key, 0.0)
            sent_vals = pillar_sentiments.get(key) or event_sentiments.get(key)
            if sent_vals:
                features[idx, 1, step] = float(np.mean(sent_vals))
            features[idx, 2, step] = rumor_counts.get(key, 0.0)

    return features, edge_index, edge_weight


def _risk_tier(score: float) -> str:
    if score >= 0.75:
        return "CRITICAL"
    if score >= 0.50:
        return "HIGH"
    if score >= 0.25:
        return "MEDIUM"
    return "LOW"


def _spread_velocity(score: float) -> str:
    if score >= 0.75:
        return "HIGH"
    if score >= 0.40:
        return "MODERATE"
    return "LOW"


@router.get("/stgnn")
def get_stgnn_forecast(
    district_code: Optional[str] = Query(default=None),
    db: Optional[Session] = Depends(get_db),
    user: TokenData = Depends(
        require_roles(
            [
                UserRole.DG_STATE_ADMIN,
                UserRole.DIVISION_HEAD,
                UserRole.DISTRICT_COLLECTOR,
                UserRole.DIO_DESK,
            ]
        )
    ),
) -> Dict[str, Any]:
    """Run live 36-district STGNN ONNX inference on ml_inference and scope output by RBAC."""
    scoped_codes = _resolve_scoped_districts(user, district_code)
    scoped_set = set(scoped_codes)
    # A neighbour outside the officer's whole area is not named, even when one district was asked for.
    area = set(_resolve_scoped_districts(user, None))

    features, edge_index, edge_weight = build_latest_stgnn_inputs(db)
    if db is None or not features.any():
        return {
            "status": "unavailable",
            "forecast_timestamp": datetime.now(timezone.utc).isoformat(),
            "forecast_horizon_hours": 6,
            "total_districts_monitored": 0,
            "provenance": "unavailable",
            "source_status": "unavailable",
            "message": "No forecast: the database is unavailable." if db is None else "No forecast: there is no recent data to forecast from.",
            "attention_weights": [],
            "dgipr_5_zone_summary": {},
            "top_critical_districts": [],
            "district_risk_matrix": [],
        }

    settings = get_settings()
    timeout_s = float(getattr(settings, "STGNN_INFERENCE_TIMEOUT_SECONDS", 15.0) or 15.0)

    try:
        async_res = infer_stgnn_onnx_task.apply_async(
            kwargs={
                "node_features": features.tolist(),
                "edge_index": edge_index.tolist(),
                "edge_weight": edge_weight.tolist(),
            },
            queue="ml_inference",
        )
        onnx_result = async_res.get(timeout=timeout_s)
    except Exception as exc:
        logger.warning("STGNN ml_inference dispatch failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="STGNN local_onnx inference worker is unavailable or timed out.",
        ) from exc

    if not isinstance(onnx_result, dict) or not isinstance(onnx_result.get("district_risk_matrix"), list):
        raise HTTPException(
            status_code=503,
            detail="STGNN inference returned an invalid payload.",
        )

    scoped_matrix: List[Dict[str, Any]] = []
    zone_accumulators: Dict[str, List[float]] = {}

    for row in onnx_result["district_risk_matrix"]:
        code = str(row.get("district_code") or "").strip().upper()
        if code not in scoped_set or code not in _CODE_TO_INDEX:
            continue
        idx = _CODE_TO_INDEX[code]
        score = round(float(row.get("risk_score", 0.0)), 4)
        division = _REV_DIVISION_BY_CODE.get(code, "Maharashtra")
        item = {
            "district_id": idx + 1,
            "district_code": code,
            "district_name": str(row.get("district_name") or _CANONICAL_NAME_BY_CODE.get(code, code)),
            "division": division,
            "risk_score": score,
            "risk_level": _risk_tier(score),
            "forecasted_volume_6h": max(0.0, round(float(row.get("forecasted_volume_6h", 0.0)), 1)),
            "forecasted_rumors_6h": max(0.0, round(float(row.get("forecasted_rumors_6h", 0.0)), 1)),
            "spread_velocity": _spread_velocity(score),
            "predicted_contagion_districts": [n for n in _NEIGHBOR_ADJACENCY.get(code, []) if n in area][:3],
        }
        scoped_matrix.append(item)

        zone_key = "Vidarbha" if division in ("Amravati", "Nagpur") else division
        zone_accumulators.setdefault(zone_key, []).append(score)

    scoped_matrix.sort(key=lambda item: item["district_id"])
    zone_summary = {
        zone: round(float(np.mean(scores)), 4)
        for zone, scores in zone_accumulators.items()
        if scores
    }
    top_critical = sorted(scoped_matrix, key=lambda item: item["risk_score"], reverse=True)[:5]

    return {
        "status": "success",
        "forecast_timestamp": datetime.now(timezone.utc).isoformat(),
        "forecast_horizon_hours": 6,
        "total_districts_monitored": len(scoped_matrix),
        "model": onnx_result.get("model", "stgnn-a3tgcn-onnx"),
        "provenance": onnx_result.get("provenance", "local_onnx"),
        "source_status": "live",
        "attention_weights": [round(float(w), 4) for w in (onnx_result.get("attention_weights") or [])],
        "dgipr_5_zone_summary": zone_summary,
        "top_critical_districts": top_critical,
        "district_risk_matrix": scoped_matrix,
    }
