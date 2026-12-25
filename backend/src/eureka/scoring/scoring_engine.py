"""Three-Pillar Weighted Composite Scoring Engine for Project EUREKA (DGIPR Maha-Command Center).

Authoritative scoring formula across strictly 36 Maharashtra administrative districts:
    S = 0.35 * P1 + 0.35 * P2 + 0.30 * P3

Pillars (inputs strictly validated and normalized to [0.0, 1.0] before weight application):
    - P1: Response Velocity & SLA Compliance (Weight: 0.35)
    - P2: Evidence Grounding & Provenance (Weight: 0.35)
    - P3: Public Sentiment & Risk Mitigation (Weight: 0.30)

Zero Silent Failures:
    Missing, null, NaN/Inf, out-of-range, or zero-denominator pillar metrics raise
    DataValidationError rather than substituting default passing grades or falling back
    to SQLite. Legacy TAT-only scoring paths are completely removed.
"""

from __future__ import annotations

import csv
import logging
import math
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from eureka.core.exceptions import DataValidationError
from eureka.core.reference_data import (
    DISTRICTS,
    EXPECTED_DISTRICT_COUNT,
    validate_district_code,
    validate_district_collection,
    validate_district_id,
    validate_district_payload,
)
from eureka.models.enums import VerificationStatus
from eureka.models.orm import (
    CanonicalEvent,
    FactCheckTicket,
    NormalizedRecord,
    PillarScoreSnapshot,
)

logger = logging.getLogger(__name__)

WEIGHT_P1_RESPONSE_VELOCITY_SLA: float = 0.35
WEIGHT_P2_EVIDENCE_GROUNDING: float = 0.35
WEIGHT_P3_PUBLIC_SENTIMENT_RISK: float = 0.30


@dataclass
class PillarScores:
    """Normalized three-pillar breakdown and weighted composite score in [0.0, 1.0]."""

    p1_response_velocity_sla: float
    p2_evidence_grounding: float
    p3_sentiment_risk: float
    total_composite_score: float
    metadata: Dict[str, Any] = field(default_factory=dict)


class CompositeScoringEngine:
    """Authoritative Three-Pillar Weighted Composite Scoring Engine for Maharashtra's 36 Districts."""

    WEIGHTS: Dict[str, float] = {
        "response_velocity_sla": WEIGHT_P1_RESPONSE_VELOCITY_SLA,
        "evidence_grounding_provenance": WEIGHT_P2_EVIDENCE_GROUNDING,
        "public_sentiment_risk": WEIGHT_P3_PUBLIC_SENTIMENT_RISK,
    }

    @staticmethod
    def _ensure_finite_number(value: Any, metric_name: str) -> float:
        """Validate that value is a non-null, non-bool, finite real number."""
        if value is None or isinstance(value, bool):
            raise DataValidationError(f"Missing or null pillar metric '{metric_name}'.")
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise DataValidationError(
                f"Invalid numeric value for '{metric_name}': {value!r}."
            ) from exc
        if math.isnan(num) or math.isinf(num):
            raise DataValidationError(
                f"Non-finite value ({num}) is prohibited for '{metric_name}'."
            )
        return num

    @classmethod
    def validate_unit_metric(cls, value: Any, metric_name: str) -> float:
        """Validate that a pillar metric is present and strictly within [0.0, 1.0]."""
        num = cls._ensure_finite_number(value, metric_name)
        if num < 0.0 or num > 1.0:
            raise DataValidationError(
                f"Pillar metric '{metric_name}'={num} out of normalized bounds [0.0, 1.0]."
            )
        return round(num, 6)

    @classmethod
    def normalize_to_unit_interval(
        cls,
        raw_value: Any,
        min_value: float,
        max_value: float,
        metric_name: str,
    ) -> float:
        """Validate raw_value within [min_value, max_value] and linearly normalize to [0.0, 1.0]."""
        if max_value <= min_value:
            raise DataValidationError(
                f"Invalid normalization range [{min_value}, {max_value}] for '{metric_name}'."
            )
        num = cls._ensure_finite_number(raw_value, metric_name)
        if num < min_value or num > max_value:
            raise DataValidationError(
                f"Raw metric '{metric_name}'={num} outside expected domain [{min_value}, {max_value}]."
            )
        normalized = (num - min_value) / (max_value - min_value)
        return cls.validate_unit_metric(normalized, metric_name)

    @classmethod
    def calculate_response_velocity_sla(
        cls,
        within_sla_count: Optional[int],
        total_events: Optional[int],
    ) -> float:
        """Compute P1 (Response Velocity & SLA Compliance) normalized to [0.0, 1.0].

        Raises DataValidationError if counts are missing, negative, or total_events <= 0.
        """
        ok_val = cls._ensure_finite_number(within_sla_count, "within_sla_count")
        tot_val = cls._ensure_finite_number(total_events, "total_events")
        if ok_val < 0 or tot_val <= 0:
            raise DataValidationError(
                f"Response Velocity & SLA requires total_events > 0 and within_sla_count >= 0 "
                f"(got within_sla_count={ok_val}, total_events={tot_val})."
            )
        if ok_val > tot_val:
            raise DataValidationError(
                f"within_sla_count ({ok_val}) cannot exceed total_events ({tot_val})."
            )
        return cls.validate_unit_metric(ok_val / tot_val, "p1_response_velocity_sla")

    @classmethod
    def calculate_evidence_grounding(
        cls,
        grounded_count: Optional[int],
        total_claims: Optional[int],
    ) -> float:
        """Compute P2 (Evidence Grounding & Provenance) normalized to [0.0, 1.0].

        Raises DataValidationError if counts are missing, negative, or total_claims <= 0.
        """
        grounded_val = cls._ensure_finite_number(grounded_count, "grounded_count")
        total_val = cls._ensure_finite_number(total_claims, "total_claims")
        if grounded_val < 0 or total_val <= 0:
            raise DataValidationError(
                f"Evidence Grounding requires total_claims > 0 and grounded_count >= 0 "
                f"(got grounded_count={grounded_val}, total_claims={total_val})."
            )
        if grounded_val > total_val:
            raise DataValidationError(
                f"grounded_count ({grounded_val}) cannot exceed total_claims ({total_val})."
            )
        return cls.validate_unit_metric(grounded_val / total_val, "p2_evidence_grounding")

    @classmethod
    def calculate_sentiment_risk(
        cls,
        positive_count: Optional[int],
        negative_count: Optional[int],
        total_classified: Optional[int],
    ) -> Tuple[float, float]:
        """Compute P3 (Public Sentiment & Risk Mitigation) in [0.0, 1.0] from classification counts.

        Returns (p3_normalized, net_sentiment_index).
        Raises DataValidationError if counts are null, invalid, or total_classified <= 0.
        """
        pos_val = cls._ensure_finite_number(positive_count, "positive_count")
        neg_val = cls._ensure_finite_number(negative_count, "negative_count")
        tot_val = cls._ensure_finite_number(total_classified, "total_classified")

        if pos_val < 0 or neg_val < 0 or tot_val <= 0:
            raise DataValidationError(
                f"Public Sentiment requires total_classified > 0 and non-negative counts "
                f"(got pos={pos_val}, neg={neg_val}, total={tot_val})."
            )
        if pos_val + neg_val > tot_val:
            raise DataValidationError(
                f"Sum of positive ({pos_val}) and negative ({neg_val}) exceeds total_classified ({tot_val})."
            )

        nsi = (pos_val - neg_val) / tot_val
        p3 = cls.normalize_to_unit_interval(nsi, -1.0, 1.0, "p3_sentiment_risk")
        return p3, round(nsi, 6)

    @classmethod
    def calculate_sentiment_risk_from_nsi(cls, net_sentiment: Optional[float]) -> float:
        """Normalize Net Sentiment Index in [-1.0, 1.0] into P3 in [0.0, 1.0]."""
        return cls.normalize_to_unit_interval(
            net_sentiment, -1.0, 1.0, "p3_sentiment_risk"
        )

    @classmethod
    def compute_composite_score(
        cls,
        p1_response_velocity_sla: Any,
        p2_evidence_grounding: Any,
        p3_sentiment_risk: Any,
        *,
        district_code: Optional[str] = None,
        district_id: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PillarScores:
        """Compute S = 0.35*P1 + 0.35*P2 + 0.30*P3 strictly over normalized [0.0, 1.0] pillars.

        Raises DataValidationError if any pillar metric is missing/null/out-of-range
        or if district metadata violates the 36-district baseline.
        """
        p1 = cls.validate_unit_metric(p1_response_velocity_sla, "p1_response_velocity_sla")
        p2 = cls.validate_unit_metric(p2_evidence_grounding, "p2_evidence_grounding")
        p3 = cls.validate_unit_metric(p3_sentiment_risk, "p3_sentiment_risk")

        meta = dict(metadata) if metadata else {}
        if district_code is not None:
            meta["district_code"] = validate_district_code(district_code)
        if district_id is not None:
            meta["district_id"] = validate_district_id(district_id)

        total = round(
            (WEIGHT_P1_RESPONSE_VELOCITY_SLA * p1)
            + (WEIGHT_P2_EVIDENCE_GROUNDING * p2)
            + (WEIGHT_P3_PUBLIC_SENTIMENT_RISK * p3),
            6,
        )
        meta["formula"] = "S = 0.35*P1 + 0.35*P2 + 0.30*P3"

        return PillarScores(
            p1_response_velocity_sla=p1,
            p2_evidence_grounding=p2,
            p3_sentiment_risk=p3,
            total_composite_score=total,
            metadata=meta,
        )

    @classmethod
    def compute_from_raw_metrics(cls, payload: Dict[str, Any]) -> PillarScores:
        """Validate district payload and normalize raw or pre-normalized pillar inputs before weighting."""
        if not isinstance(payload, dict):
            raise DataValidationError("Scoring payload must be a dictionary.")

        validate_district_payload(payload)

        # Resolve P1: Response Velocity & SLA Compliance
        if "p1_response_velocity_sla" in payload or "p1" in payload:
            raw_p1 = payload.get("p1_response_velocity_sla", payload.get("p1"))
            p1 = cls.validate_unit_metric(raw_p1, "p1_response_velocity_sla")
        elif "within_sla_count" in payload or "total_events" in payload:
            p1 = cls.calculate_response_velocity_sla(
                payload.get("within_sla_count"),
                payload.get("total_events"),
            )
        else:
            raise DataValidationError(
                "Missing P1 (Response Velocity & SLA Compliance) metric in payload."
            )

        # Resolve P2: Evidence Grounding & Provenance
        if "p2_evidence_grounding" in payload or "p2" in payload:
            raw_p2 = payload.get("p2_evidence_grounding", payload.get("p2"))
            p2 = cls.validate_unit_metric(raw_p2, "p2_evidence_grounding")
        elif "grounded_count" in payload or "total_claims" in payload:
            p2 = cls.calculate_evidence_grounding(
                payload.get("grounded_count"),
                payload.get("total_claims"),
            )
        else:
            raise DataValidationError(
                "Missing P2 (Evidence Grounding & Provenance) metric in payload."
            )

        # Resolve P3: Public Sentiment & Risk Mitigation
        if "p3_sentiment_risk" in payload or "p3" in payload:
            raw_p3 = payload.get("p3_sentiment_risk", payload.get("p3"))
            p3 = cls.validate_unit_metric(raw_p3, "p3_sentiment_risk")
        elif "net_sentiment" in payload:
            p3 = cls.calculate_sentiment_risk_from_nsi(payload.get("net_sentiment"))
        elif (
            "positive_count" in payload
            or "negative_count" in payload
            or "total_classified" in payload
        ):
            p3, _ = cls.calculate_sentiment_risk(
                payload.get("positive_count"),
                payload.get("negative_count"),
                payload.get("total_classified"),
            )
        else:
            raise DataValidationError(
                "Missing P3 (Public Sentiment & Risk Mitigation) metric in payload."
            )

        return cls.compute_composite_score(
            p1,
            p2,
            p3,
            district_code=payload.get("district_code"),
            district_id=payload.get("district_id"),
        )

    @classmethod
    def compute_district_rollup(
        cls,
        district_records: Sequence[Dict[str, Any]],
        *,
        require_complete_state: bool = True,
    ) -> Dict[str, Any]:
        """Compute ranked district scores and statewide rollup across Maharashtra's 36 districts."""
        validate_district_collection(
            district_records, require_complete_state=require_complete_state
        )

        scored: List[Dict[str, Any]] = []
        for rec in district_records:
            res = cls.compute_from_raw_metrics(rec)
            scored.append({
                "district_code": res.metadata.get("district_code"),
                "district_id": res.metadata.get("district_id"),
                "district": rec.get("district") or rec.get("name_en"),
                "division": rec.get("division"),
                "p1_response_velocity_sla": res.p1_response_velocity_sla,
                "p2_evidence_grounding": res.p2_evidence_grounding,
                "p3_sentiment_risk": res.p3_sentiment_risk,
                "total_composite_score": res.total_composite_score,
            })

        scored.sort(key=lambda r: r["total_composite_score"], reverse=True)
        for rank, item in enumerate(scored, start=1):
            item["rank"] = rank

        count = len(scored)
        return {
            "expected_districts": EXPECTED_DISTRICT_COUNT,
            "total_districts": count,
            "statewide_composite_score": round(
                sum(s["total_composite_score"] for s in scored) / count, 6
            ),
            "avg_p1_response_velocity_sla": round(
                sum(s["p1_response_velocity_sla"] for s in scored) / count, 6
            ),
            "avg_p2_evidence_grounding": round(
                sum(s["p2_evidence_grounding"] for s in scored) / count, 6
            ),
            "avg_p3_sentiment_risk": round(
                sum(s["p3_sentiment_risk"] for s in scored) / count, 6
            ),
            "districts": scored,
        }

    @classmethod
    def resolve_seed_dir(cls, seed_dir: Optional[str] = None) -> Path:
        """Resolve path to directory containing seed CSV datasets."""
        if seed_dir:
            p = Path(seed_dir)
            if p.exists():
                return p
        candidates = [
            Path("backend/seed_data"),
            Path("project-eureka/seed_data"),
            Path("seed_data"),
            Path(__file__).resolve().parent.parent.parent.parent / "seed_data",
            Path(__file__).resolve().parent.parent.parent.parent
            / "Maha_Command_Center_Student_Pack"
            / "Maha_Command_Center_Student_Pack"
            / "2_Seed_Data",
        ]
        for c in candidates:
            if c.exists() and (c / "districts.csv").exists():
                return c
        if Path("backend/seed_data").exists():
            return Path("backend/seed_data")
        return Path("project-eureka/seed_data")

    @classmethod
    def compute_district_scores_from_csv(
        cls, seed_dir: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Compute normalized [0.0, 1.0] three-pillar scores for all 36 districts from CSV datasets.

        Raises DataValidationError if district count != 36 or any required pillar input is missing.
        """
        resolved_dir = cls.resolve_seed_dir(seed_dir)
        required_files = [
            "districts.csv",
            "press_releases.csv",
            "media_clippings.csv",
            "fact_check_tickets.csv",
        ]
        for fname in required_files:
            if not (resolved_dir / fname).exists():
                raise DataValidationError(
                    f"Required scoring dataset '{fname}' missing in '{resolved_dir}'."
                )

        with open(resolved_dir / "districts.csv", mode="r", encoding="utf-8-sig") as f:
            districts = list(csv.DictReader(f))

        validate_district_collection(districts, require_complete_state=True)
        canonical_codes_by_name = {
            district_name.strip().casefold(): code
            for code, _division, district_name, _name_mr, former_name in DISTRICTS
            for district_name in (district_name, former_name)
            if district_name
        }

        prs_by_district: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        with open(resolved_dir / "press_releases.csv", mode="r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                validate_district_id(row.get("district_id"))
                prs_by_district[str(int(row["district_id"]))].append(row)

        mcs_by_district: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        with open(resolved_dir / "media_clippings.csv", mode="r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                validate_district_id(row.get("district_id"))
                mcs_by_district[str(int(row["district_id"]))].append(row)

        fcs_by_district: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        with open(resolved_dir / "fact_check_tickets.csv", mode="r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                validate_district_id(row.get("district_id"))
                fcs_by_district[str(int(row["district_id"]))].append(row)

        results: List[Dict[str, Any]] = []

        for d in districts:
            did = validate_district_id(d.get("district_id"))
            did_key = str(did)
            name_en = d.get("name_en")
            division = d.get("division")
            if not name_en or not division:
                raise DataValidationError(
                    f"Missing district name or division for district_id={did}."
                )
            district_code = canonical_codes_by_name.get(name_en.strip().casefold())
            if district_code is None:
                raise DataValidationError(
                    f"District '{name_en}' (ID {did}) is not present in canonical reference data."
                )

            p_list = prs_by_district.get(did_key, [])
            m_list = mcs_by_district.get(did_key, [])
            f_list = fcs_by_district.get(did_key, [])

            # P1: Response Velocity & SLA Compliance
            # Combines rapid press-release response (<= 60 min) and crisis refutation SLA (< 90 min)
            n_rel = len(p_list)
            crisis_total = len(f_list)
            sla_denom = n_rel + crisis_total
            if sla_denom == 0:
                raise DataValidationError(
                    f"District '{name_en}' (ID {did}) missing response/SLA records."
                )

            pr_ok = 0
            for pr in p_list:
                ttm = cls._ensure_finite_number(
                    pr.get("turnaround_time_minutes"), "turnaround_time_minutes"
                )
                if ttm <= 60.0:
                    pr_ok += 1

            crisis_ok = 0
            for fc in f_list:
                raw_rtm = fc.get("resolution_time_minutes")
                if raw_rtm is None or str(raw_rtm).strip() == "":
                    # Pending / unresolved ticket has no refutation time yet -> SLA not met
                    continue
                rtm = cls._ensure_finite_number(raw_rtm, "resolution_time_minutes")
                if rtm < 90.0:
                    crisis_ok += 1

            p1 = cls.calculate_response_velocity_sla(pr_ok + crisis_ok, sla_denom)

            # P2: Evidence Grounding & Provenance
            # Requires both authoritative press release and verified media clipping provenance
            if n_rel == 0 or len(m_list) == 0:
                raise DataValidationError(
                    f"District '{name_en}' (ID {did}) missing evidence grounding datasets."
                )
            grounded_clips = sum(
                1
                for m in m_list
                if bool((m.get("source_url") or "").strip())
                and str(m.get("is_top5_daily", "0")).strip() == "1"
            )
            grounded_prs = sum(
                1 for pr in p_list if bool((pr.get("department_id") or "").strip())
            )
            p2 = cls.calculate_evidence_grounding(
                grounded_prs + grounded_clips,
                n_rel + len(m_list),
            )

            # P3: Public Sentiment & Risk Mitigation
            sent_scores = [
                cls._ensure_finite_number(m.get("sentiment_score"), "sentiment_score")
                for m in m_list
            ]
            net_sentiment = sum(sent_scores) / len(sent_scores)
            p3 = cls.calculate_sentiment_risk_from_nsi(net_sentiment)

            composite = cls.compute_composite_score(p1, p2, p3, district_id=did)

            velocity_pct = round(100.0 * pr_ok / n_rel, 1)
            pos_share_pct = round(
                100.0
                * sum(1 for m in m_list if (m.get("sentiment_label") or "").lower() == "positive")
                / len(m_list),
                1,
            )
            top5_share_pct = round(
                100.0
                * sum(1 for m in m_list if str(m.get("is_top5_daily", "0")) == "1")
                / len(m_list),
                1,
            )

            results.append({
                "district_id": did,
                "district_code": district_code,
                "district": name_en,
                "division": division,
                "releases": n_rel,
                "net_sentiment": round(net_sentiment, 3),
                "crisis_ok": crisis_ok,
                "crisis_total": crisis_total,
                "p1_response_velocity_sla": composite.p1_response_velocity_sla,
                "p2_evidence_grounding": composite.p2_evidence_grounding,
                "p3_sentiment_risk": composite.p3_sentiment_risk,
                "total_score": composite.total_composite_score,
                "output_velocity_pct": velocity_pct,
                "positive_share_pct": pos_share_pct,
                "top5_share_pct": top5_share_pct,
            })

        results.sort(key=lambda r: r["total_score"], reverse=True)
        for rank, r in enumerate(results, start=1):
            r["rank"] = rank

        return results

    @classmethod
    def get_district_score(
        cls, district_id: int, seed_dir: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Fetch validated three-pillar score breakdown for a specific Maharashtra district [1, 36]."""
        valid_id = validate_district_id(district_id)
        all_districts = cls.compute_district_scores_from_csv(seed_dir)
        for d in all_districts:
            if d["district_id"] == valid_id:
                return d
        return None

    @classmethod
    def compute_window_scores(
        cls,
        session: Session,
        window_hours: int = 24,
        district_code: Optional[str] = None,
    ) -> PillarScoreSnapshot:
        """Query PostgreSQL window metrics and persist a validated three-pillar PillarScoreSnapshot.

        Raises DataValidationError if session is invalid, dialect is unauthorized SQLite,
        district_code violates the 36-district baseline, or any pillar has missing metrics.
        """
        if session is None:
            raise DataValidationError("Active database session is required for window scoring.")

        bind = session.get_bind()
        if bind is not None and "sqlite" in bind.dialect.name.lower():
            from eureka.core.database import is_sqlite_fallback_allowed
            if not is_sqlite_fallback_allowed():
                raise DataValidationError(
                    "SQLite fallback is prohibited during production/staging scoring."
                )

        validated_code = validate_district_code(district_code) if district_code is not None else None

        now = datetime.now(timezone.utc)
        window_start = now - timedelta(hours=window_hours)

        # P1: Response Velocity & SLA Compliance (90-min Crisis SLA resolution ratio)
        rumor_tot_stmt = select(func.count(FactCheckTicket.id)).where(
            FactCheckTicket.event_timestamp >= window_start,
            FactCheckTicket.is_rumor.is_(True),
        )
        rumor_ref_stmt = select(func.count(FactCheckTicket.id)).where(
            FactCheckTicket.event_timestamp >= window_start,
            FactCheckTicket.is_rumor.is_(True),
            FactCheckTicket.refuted_within_sla_90m.is_(True),
        )
        if validated_code:
            rumor_tot_stmt = rumor_tot_stmt.join(
                CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id
            ).where(CanonicalEvent.district_code == validated_code)
            rumor_ref_stmt = rumor_ref_stmt.join(
                CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id
            ).where(CanonicalEvent.district_code == validated_code)

        total_rumors = session.execute(rumor_tot_stmt).scalar()
        refuted_90m = session.execute(rumor_ref_stmt).scalar()
        p1 = cls.calculate_response_velocity_sla(refuted_90m, total_rumors)

        # P2: Evidence Grounding & Provenance (normalized records / verified canonical events ratio)
        ev_tot_stmt = select(func.count(CanonicalEvent.id)).where(
            CanonicalEvent.last_updated_at >= window_start
        )
        ev_ver_stmt = select(func.count(CanonicalEvent.id)).where(
            CanonicalEvent.last_updated_at >= window_start,
            CanonicalEvent.verification_status == VerificationStatus.VERIFIED.value,
        )
        if validated_code:
            ev_tot_stmt = ev_tot_stmt.where(CanonicalEvent.district_code == validated_code)
            ev_ver_stmt = ev_ver_stmt.where(CanonicalEvent.district_code == validated_code)

        total_events = session.execute(ev_tot_stmt).scalar()
        verified_events = session.execute(ev_ver_stmt).scalar()
        p2 = cls.calculate_evidence_grounding(verified_events, total_events)

        # P3: Public Sentiment & Risk Mitigation (classified CanonicalEvents NSI normalized to [0.0, 1.0])
        pos_stmt = select(func.count(CanonicalEvent.id)).where(
            CanonicalEvent.last_updated_at >= window_start,
            func.lower(CanonicalEvent.sentiment_label) == "positive",
        )
        neg_stmt = select(func.count(CanonicalEvent.id)).where(
            CanonicalEvent.last_updated_at >= window_start,
            func.lower(CanonicalEvent.sentiment_label) == "negative",
        )
        tot_stmt = select(func.count(CanonicalEvent.id)).where(
            CanonicalEvent.last_updated_at >= window_start,
            CanonicalEvent.sentiment_label.is_not(None),
        )
        if validated_code:
            pos_stmt = pos_stmt.where(CanonicalEvent.district_code == validated_code)
            neg_stmt = neg_stmt.where(CanonicalEvent.district_code == validated_code)
            tot_stmt = tot_stmt.where(CanonicalEvent.district_code == validated_code)

        pos_count = session.execute(pos_stmt).scalar()
        neg_count = session.execute(neg_stmt).scalar()
        tot_classified = session.execute(tot_stmt).scalar()
        p3, nsi = cls.calculate_sentiment_risk(pos_count, neg_count, tot_classified)

        composite = cls.compute_composite_score(
            p1, p2, p3, district_code=validated_code
        )

        # Persist into PillarScoreSnapshot schema (tat_score legacy column zeroed)
        snapshot = PillarScoreSnapshot(
            id=uuid.uuid4(),
            window_start=window_start,
            window_end=now,
            volume_score=composite.p1_response_velocity_sla,
            tat_score=0.0,
            sentiment_score=composite.p2_evidence_grounding,
            crisis_sla_score=composite.p3_sentiment_risk,
            total_composite_score=composite.total_composite_score,
            calculation_metadata={
                "formula": "S = 0.35*P1 + 0.35*P2 + 0.30*P3",
                "district_code": validated_code,
                "p1_response_velocity_sla": composite.p1_response_velocity_sla,
                "p2_evidence_grounding_provenance": composite.p2_evidence_grounding,
                "p3_public_sentiment_risk": composite.p3_sentiment_risk,
                "total_rumors": total_rumors,
                "refuted_within_90m": refuted_90m,
                "total_events": total_events,
                "verified_events": verified_events,
                "positive_events": pos_count,
                "negative_events": neg_count,
                "nsi": nsi,
            },
            created_at=now,
        )
        session.add(snapshot)
        session.commit()

        logger.info(
            "Computed Three-Pillar Composite Snapshot %s: %.4f (P1: %.4f, P2: %.4f, P3: %.4f)",
            snapshot.id,
            composite.total_composite_score,
            composite.p1_response_velocity_sla,
            composite.p2_evidence_grounding,
            composite.p3_sentiment_risk,
        )
        return snapshot
