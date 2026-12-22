"""Deterministic ML Guardrail, PII Scrubbing & Human Feedback Hook for EUREKA NLP."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from eureka.core.config import get_settings
from eureka.core.reference_data import validate_district_code
from eureka.models.enums import UserRole
from eureka.models.orm import HumanReviewAction

POLICY_VERSION = "eureka-ml-policy-v1"

# Order matters: Aadhaar (12 digits) and email before Indian mobile (10 digits)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[\s\-]?\d{4}[\s\-]?\d{4}(?!\d)")
_PHONE_IN_RE = re.compile(r"(?<!\d)(?:\+91[\s\-]?|0)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)")

_CANONICAL_SENTIMENT_LABELS = {"positive", "neutral", "negative"}


def _normalize_sentiment_label(raw_label: str) -> str:
    val = str(raw_label or "").strip().lower()
    if val in _CANONICAL_SENTIMENT_LABELS:
        return val
    raise ValueError(
        f"Invalid sentiment label '{raw_label}'. Expected one of {sorted(_CANONICAL_SENTIMENT_LABELS)}."
    )


def scrub_pii(text: Optional[str]) -> Tuple[str, List[str]]:
    """Redact emails, Aadhaar-like 12-digit IDs, and Indian phone numbers from text."""
    if not text:
        return "", []

    flags: List[str] = []
    scrubbed = str(text)

    if _EMAIL_RE.search(scrubbed):
        scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
        flags.append("pii_email_scrubbed")

    if _AADHAAR_RE.search(scrubbed):
        scrubbed = _AADHAAR_RE.sub("[REDACTED_AADHAAR]", scrubbed)
        flags.append("pii_aadhaar_scrubbed")

    if _PHONE_IN_RE.search(scrubbed):
        scrubbed = _PHONE_IN_RE.sub("[REDACTED_PHONE]", scrubbed)
        flags.append("pii_phone_scrubbed")

    return scrubbed, sorted(flags)


class MlPolicyGuardrail:
    """Auditable policy wrapper applying PII redaction and confidence gating to ML outputs."""

    policy_version: str = POLICY_VERSION

    @staticmethod
    def scrub_pii(text: Optional[str]) -> Tuple[str, List[str]]:
        """Redact emails, Aadhaar-like 12-digit IDs, and Indian phone numbers from text."""
        return scrub_pii(text)

    def __init__(
        self,
        *,
        confidence_threshold: Optional[float] = None,
        policy_version: str = POLICY_VERSION,
    ) -> None:
        settings = get_settings()
        threshold = (
            float(confidence_threshold)
            if confidence_threshold is not None
            else float(getattr(settings, "ML_CONFIDENCE_THRESHOLD", 0.55))
        )
        self.confidence_threshold = max(0.0, min(1.0, threshold))
        self.policy_version = policy_version

    def apply(
        self,
        prediction: Dict[str, Any],
        *,
        source_text: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Stamp deterministic policy metadata and abstain low-confidence predictions."""
        out = dict(prediction)
        confidence = float(out.get("score", out.get("confidence", 0.0)) or 0.0)

        scrubbed_text, pii_flags = scrub_pii(source_text) if source_text is not None else ("", [])
        flags: List[str] = list(pii_flags)

        below_threshold = confidence < self.confidence_threshold
        if below_threshold:
            flags.append("low_confidence_abstained")
            decision_reason = (
                f"Confidence {confidence:.4f} is below threshold {self.confidence_threshold:.2f}; "
                "routed to human review without automated crisis escalation."
            )
        else:
            decision_reason = (
                f"Confidence {confidence:.4f} meets policy threshold {self.confidence_threshold:.2f}."
            )

        out["abstained"] = below_threshold
        out["requires_human_review"] = below_threshold
        out["confidence_threshold"] = self.confidence_threshold
        out["policy_version"] = self.policy_version
        out["guardrail_flags"] = flags
        out["decision_reason"] = decision_reason
        if source_text is not None:
            out["scrubbed_text"] = scrubbed_text
        return out


def build_feedback_sample(
    *,
    original_label: str,
    corrected_label: str,
    district_code: str,
    reviewer_role: UserRole | str,
    text: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a PII-scrubbed, district-validated feedback sample for MuRIL fine-tuning."""
    canonical_district = validate_district_code(district_code)
    orig = _normalize_sentiment_label(original_label)
    corr = _normalize_sentiment_label(corrected_label)
    role_val = reviewer_role.value if hasattr(reviewer_role, "value") else str(reviewer_role)
    scrubbed_text, pii_flags = scrub_pii(text)
    return {
        "original_label": orig,
        "corrected_label": corr,
        "district_code": canonical_district,
        "reviewer_role": role_val,
        "text": scrubbed_text if text is not None else None,
        "pii_flags": pii_flags,
        "policy_version": POLICY_VERSION,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }


def record_label_override(
    session: Session,
    *,
    entity_id: uuid.UUID,
    original_label: str,
    corrected_label: str,
    district_code: str,
    reviewer_id: str,
    reviewer_role: UserRole | str,
    text: Optional[str] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist an auditable human sentiment override in human_review_actions."""
    sample = build_feedback_sample(
        original_label=original_label,
        corrected_label=corrected_label,
        district_code=district_code,
        reviewer_role=reviewer_role,
        text=text,
    )
    scrubbed_notes, _ = scrub_pii(notes)
    role_str = sample["reviewer_role"]
    audit_payload = {
        "district_code": sample["district_code"],
        "policy_version": POLICY_VERSION,
        "pii_flags": sample["pii_flags"],
        "notes": scrubbed_notes or None,
    }
    action = HumanReviewAction(
        id=uuid.uuid4(),
        entity_type="ML_SENTIMENT_OVERRIDE",
        entity_id=entity_id,
        reviewer_id=reviewer_id,
        role=role_str,
        previous_state=sample["original_label"],
        new_state=sample["corrected_label"],
        action_taken="LABEL_OVERRIDE",
        comments=json.dumps(audit_payload, ensure_ascii=False),
        created_at=datetime.now(timezone.utc),
    )
    session.add(action)
    session.commit()
    sample["review_action_id"] = str(action.id)
    sample["entity_id"] = str(entity_id)
    return sample
