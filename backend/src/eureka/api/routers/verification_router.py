"""Verification desk: chosen officers change a verification status only with rechecked proof.

Order for every change: open a case, add proof, recheck, publish.
"""

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from eureka.api.auth import TokenData, get_current_user, require_roles
from eureka.core.database import sync_db_context
from eureka.core.division_scope import resolve_division_district_codes
from eureka.core.reference_data import DISTRICTS, VALID_DISTRICT_CODES
from eureka.models.enums import AggregateType, CanonicalEventStatus, OutboxEventStatus, UserRole, VerificationStatus
from eureka.models.orm import (
    CanonicalEvent, EventSourceLink, HumanReviewAction, NormalizedRecord, OutboxEvent, RawEvent, VerificationCase,
    VerificationOfficer, VerificationProof,
)
from eureka.verification.proofs import KINDS, MAX_FILE_BYTES, ProofError, content_hash, fingerprint, normalise, recheck

router = APIRouter(prefix="/api/v1/verification", tags=["Verification Desk"])

MAX_PROOFS = 10
RECHECK_VALID = timedelta(hours=24)
_CODES_BY_NAME = {name.lower(): code for code, _division, name, _name_mr, _former in DISTRICTS}


class OfficerRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._@-]+$")


class CaseRequest(BaseModel):
    decision: VerificationStatus
    reason: str = Field(min_length=10, max_length=2000)


class PublishRequest(BaseModel):
    warnings_checked: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _value(item: Any) -> str:
    return getattr(item, "value", item)


def _may_verify(session: Any, user: TokenData) -> bool:
    officer = session.get(VerificationOfficer, user.username)
    return officer is not None and officer.revoked_at is None


def _require_officer(session: Any, user: TokenData) -> None:
    if not _may_verify(session, user):
        raise HTTPException(status_code=403, detail="You are not on the list of verification officers.")


def _area(user: TokenData) -> Optional[List[str]]:
    """District codes and names this officer may handle, or None for the whole state."""
    if user.role == UserRole.DG_STATE_ADMIN:
        return None
    codes = set(resolve_division_district_codes(user.division)) if user.role == UserRole.DIVISION_HEAD else {user.district_code}
    codes &= set(VALID_DISTRICT_CODES)
    # Collected news sometimes holds a district's name instead of its code.
    return [*codes, *(name for _code, _division, name, _mr, _former in DISTRICTS if _code in codes)]


def _get_event(session: Any, event_id: uuid.UUID, user: TokenData, lock: bool = False) -> CanonicalEvent:
    event, area = session.get(CanonicalEvent, event_id, with_for_update=lock), _area(user)
    if event is None or (area is not None and event.district_code not in area):
        raise HTTPException(status_code=404, detail="Content not found in your area.")
    return event


def _sources(session: Any, event_ids: List[uuid.UUID]) -> Dict[uuid.UUID, Dict[str, Any]]:
    """Collected-source details per event. Sample events have none."""
    rows = session.execute(
        select(EventSourceLink.canonical_event_id, RawEvent.raw_metadata)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(EventSourceLink.canonical_event_id.in_(event_ids))
    )
    return {event_id: metadata for event_id, metadata in rows if (metadata or {}).get("ingested_via")}


def _event_json(event: CanonicalEvent, source: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = source or {}
    code = event.district_code if event.district_code in VALID_DISTRICT_CODES else _CODES_BY_NAME.get((event.district_code or "").lower())
    return {
        "id": str(event.id), "title": event.title, "summary": event.summary[:600], "district_code": code,
        "verification_status": _value(event.verification_status), "status": _value(event.status),
        "published_at": _aware(event.first_detected_at).isoformat(), "outlet": source.get("outlet"), "source_url": source.get("url"),
    }


def _proof_json(proof: VerificationProof) -> Dict[str, Any]:
    return {
        "id": str(proof.id), "kind": proof.kind, "title": proof.title, "issuer": proof.issuer, "reference": proof.reference,
        "issued_on": proof.issued_on.isoformat() if proof.issued_on else None, "url": proof.url, "quote": proof.quote,
        "mime_type": proof.mime_type, "size_bytes": proof.size_bytes, "sha256": proof.sha256, "added_by": proof.added_by,
        "added_at": _aware(proof.added_at).isoformat(),
    }


def _case_json(case: VerificationCase) -> Dict[str, Any]:
    return {
        "id": str(case.id), "event_id": str(case.event_id), "decision": case.decision, "reason": case.reason, "state": case.state,
        "previous_verification": case.previous_verification, "opened_by": case.opened_by,
        "opened_at": _aware(case.opened_at).isoformat(), "checks": case.checks,
        "checked_at": _aware(case.checked_at).isoformat() if case.checked_at else None, "closed_by": case.closed_by,
        "closed_at": _aware(case.closed_at).isoformat() if case.closed_at else None,
        "proofs": [_proof_json(proof) for proof in case.proofs if proof.removed_at is None],
    }


def _open_case(session: Any, case_id: uuid.UUID, user: TokenData) -> VerificationCase:
    """An open case locked for a change, inside the officer's area."""
    _require_officer(session, user)
    case = session.get(VerificationCase, case_id, with_for_update=True)
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found.")
    _get_event(session, case.event_id, user)
    if case.state != "open":
        raise HTTPException(status_code=409, detail="This case is already closed.")
    return case


def _clear_recheck(case: VerificationCase) -> None:
    case.checks = case.checked_fingerprint = case.checked_at = None


def _audit(session: Any, entity_type: str, entity_id: uuid.UUID, user: TokenData, old: str, new: str, action: str, note: str) -> None:
    session.add(HumanReviewAction(
        id=uuid.uuid4(), entity_type=entity_type, entity_id=entity_id, reviewer_id=user.username, role=user.role,
        previous_state=old, new_state=new, action_taken=action, comments=note, created_at=_now(),
    ))


@router.get("/me")
def my_rights(user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    with sync_db_context() as session:
        return {
            "can_verify": _may_verify(session, user), "can_manage": user.role == UserRole.DG_STATE_ADMIN,
            "proof_kinds": {kind: list(rules["needs"]) for kind, rules in KINDS.items()},
        }


@router.get("/officers")
def list_officers(user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN]))) -> List[Dict[str, Any]]:
    with sync_db_context() as session:
        officers = session.scalars(select(VerificationOfficer).where(VerificationOfficer.revoked_at.is_(None)).order_by(VerificationOfficer.username))
        return [{"username": o.username, "granted_by": o.granted_by, "granted_at": _aware(o.granted_at).isoformat()} for o in officers]


def _officer_audit(session: Any, username: str, user: TokenData, old: str, new: str, action: str) -> None:
    # The log needs a UUID, and officers are known by name, so each name gets a fixed one.
    _audit(session, "VerificationOfficer", uuid.uuid5(uuid.NAMESPACE_URL, f"officer:{username}"), user, old, new, action, username)


@router.post("/officers", status_code=201)
def add_officer(body: OfficerRequest, user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN]))) -> Dict[str, str]:
    with sync_db_context() as session:
        officer = session.get(VerificationOfficer, body.username)
        if officer is None or officer.revoked_at is not None:
            officer = officer or VerificationOfficer(username=body.username)
            officer.granted_by, officer.granted_at, officer.revoked_by, officer.revoked_at = user.username, _now(), None, None
            session.add(officer)
            _officer_audit(session, body.username, user, "none", "active", "GRANT_VERIFICATION")
            session.commit()
    return {"username": body.username}


@router.delete("/officers/{username}", status_code=204)
def remove_officer(username: str, user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN]))) -> None:
    with sync_db_context() as session:
        officer = session.get(VerificationOfficer, username)
        if officer is None or officer.revoked_at is not None:
            raise HTTPException(status_code=404, detail="This officer is not on the list.")
        officer.revoked_by, officer.revoked_at = user.username, _now()
        _officer_audit(session, username, user, "active", "none", "REVOKE_VERIFICATION")
        session.commit()


@router.get("/events")
def list_events(
    state: VerificationStatus = VerificationStatus.UNVERIFIED,
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=30, ge=1, le=100),
    user: TokenData = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    """Collected content in one verification state, newest first. Sample events are left out."""
    collected = (
        select(EventSourceLink.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(EventSourceLink.canonical_event_id == CanonicalEvent.id, RawEvent.raw_metadata["ingested_via"].as_string().is_not(None))
    )
    with sync_db_context() as session:
        _require_officer(session, user)
        stmt = select(CanonicalEvent).where(CanonicalEvent.verification_status == state.value, collected.exists())
        if (area := _area(user)) is not None:
            stmt = stmt.where(CanonicalEvent.district_code.in_(area))
        if q.strip():
            stmt = stmt.where(or_(
                CanonicalEvent.title.icontains(q.strip(), autoescape=True), CanonicalEvent.summary.icontains(q.strip(), autoescape=True),
            ))
        events = session.scalars(stmt.order_by(CanonicalEvent.first_detected_at.desc()).limit(limit)).all()
        ids = [event.id for event in events]
        sources = _sources(session, ids)
        opened = set(session.scalars(select(VerificationCase.event_id).where(VerificationCase.event_id.in_(ids), VerificationCase.state == "open")))
        return [{**_event_json(event, sources.get(event.id)), "has_open_case": event.id in opened} for event in events]


@router.get("/events/{event_id}")
def event_history(event_id: uuid.UUID, user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    """The content with every case about it, newest first."""
    with sync_db_context() as session:
        _require_officer(session, user)
        event = _get_event(session, event_id, user)
        cases = session.scalars(
            select(VerificationCase).where(VerificationCase.event_id == event_id).order_by(VerificationCase.opened_at.desc())
        ).all()
        return {
            "event": _event_json(event, _sources(session, [event_id]).get(event_id)), "cases": [_case_json(case) for case in cases],
        }


@router.post("/events/{event_id}/cases", status_code=201)
def open_case(event_id: uuid.UUID, body: CaseRequest, user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    with sync_db_context() as session:
        _require_officer(session, user)
        event = _get_event(session, event_id, user)
        if not _sources(session, [event_id]):
            raise HTTPException(status_code=409, detail="This is a sample event, so it cannot be verified.")
        if _value(event.verification_status) == body.decision.value:
            raise HTTPException(status_code=409, detail="The content already has this status.")
        case = VerificationCase(
            id=uuid.uuid4(), event_id=event_id, decision=body.decision.value, reason=body.reason.strip(), state="open",
            previous_verification=_value(event.verification_status), content_hash=content_hash(event),
            opened_by=user.username, opened_at=_now(),
        )
        session.add(case)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail="This content already has an open case.") from exc
        return _case_json(case)


@router.post("/cases/{case_id}/proofs", status_code=201)
def add_proof(
    case_id: uuid.UUID,
    kind: str = Form(max_length=20),
    quote: str = Form(max_length=1000),
    title: Optional[str] = Form(default=None, max_length=300),
    issuer: Optional[str] = Form(default=None, max_length=200),
    reference: Optional[str] = Form(default=None, max_length=200),
    issued_on: Optional[date] = Form(default=None),
    url: Optional[str] = Form(default=None, max_length=2000),
    file: Optional[UploadFile] = File(default=None),
    user: TokenData = Depends(get_current_user),
) -> Dict[str, Any]:
    with sync_db_context() as session:
        case = _open_case(session, case_id, user)
        current = [proof for proof in case.proofs if proof.removed_at is None]
        if len(current) >= MAX_PROOFS:
            raise HTTPException(status_code=409, detail=f"A case can hold {MAX_PROOFS} proofs.")
        try:
            record = normalise(kind, {
                "title": title, "issuer": issuer, "reference": reference, "issued_on": issued_on, "url": url, "quote": quote,
            }, file.file.read(MAX_FILE_BYTES + 1) if file else None)
        except ProofError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if record["sha256"] and record["sha256"] in {proof.sha256 for proof in current}:
            raise HTTPException(status_code=409, detail="This file is already in the case.")
        proof = VerificationProof(id=uuid.uuid4(), added_by=user.username, added_at=_now(), **record)
        case.proofs.append(proof)
        _clear_recheck(case)
        session.commit()
        return _case_json(case)


@router.delete("/cases/{case_id}/proofs/{proof_id}")
def remove_proof(case_id: uuid.UUID, proof_id: uuid.UUID, user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    """Takes a proof out of the case. The row stays for the record."""
    with sync_db_context() as session:
        case = _open_case(session, case_id, user)
        proof = next((item for item in case.proofs if item.id == proof_id and item.removed_at is None), None)
        if proof is None:
            raise HTTPException(status_code=404, detail="Proof not found.")
        proof.removed_at = _now()
        _clear_recheck(case)
        session.commit()
        return _case_json(case)


@router.get("/cases/{case_id}/proofs/{proof_id}/file")
def proof_file(case_id: uuid.UUID, proof_id: uuid.UUID, user: TokenData = Depends(get_current_user)) -> Response:
    with sync_db_context() as session:
        _require_officer(session, user)
        proof = session.get(VerificationProof, proof_id)
        if proof is None or proof.case_id != case_id or not proof.content:
            raise HTTPException(status_code=404, detail="File not found.")
        _get_event(session, proof.case.event_id, user)
        extension = proof.mime_type.rsplit("/", 1)[-1]
        return Response(proof.content, media_type=proof.mime_type, headers={
            "Content-Disposition": f'attachment; filename="proof-{proof.id}.{extension}"',
            "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
        })


@router.post("/cases/{case_id}/recheck")
def recheck_case(case_id: uuid.UUID, user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    with sync_db_context() as session:
        case = _open_case(session, case_id, user)
        event = _get_event(session, case.event_id, user)
        proofs = [proof for proof in case.proofs if proof.removed_at is None]
        hashes = [proof.sha256 for proof in proofs if proof.sha256]
        reused = session.scalars(
            select(VerificationProof.sha256).join(VerificationCase)
            .where(VerificationProof.sha256.in_(hashes), VerificationCase.event_id != event.id)
        ).all()
        own_url = (_sources(session, [event.id]).get(event.id) or {}).get("url")
        case.checks = recheck(event, proofs, own_url, reused, case.content_hash)
        case.checked_fingerprint, case.checked_at = fingerprint(event, proofs), _now()
        session.commit()
        return _case_json(case)


@router.post("/cases/{case_id}/publish")
def publish_case(case_id: uuid.UUID, body: PublishRequest, user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    """Sets the new status once a fresh recheck has no failures and every warning was looked at."""
    with sync_db_context() as session:
        case = _open_case(session, case_id, user)
        event = _get_event(session, case.event_id, user, lock=True)
        proofs = [proof for proof in case.proofs if proof.removed_at is None]
        if not case.checks or _now() - _aware(case.checked_at) > RECHECK_VALID or case.checked_fingerprint != fingerprint(event, proofs):
            raise HTTPException(status_code=409, detail="Recheck the proofs before publishing.")
        results = {check["result"] for check in case.checks}
        if "fail" in results:
            raise HTTPException(status_code=409, detail="A check failed. Fix the proofs and recheck.")
        if "warn" in results and not body.warnings_checked:
            raise HTTPException(status_code=409, detail="Confirm that you checked every warning.")
        if _value(event.verification_status) != case.previous_verification:
            raise HTTPException(status_code=409, detail="The status changed after this case was opened. Open a new case.")

        event.verification_status = case.decision
        # Copilot search reads only approved content, so verified news has to leave the review queue too.
        if case.decision == VerificationStatus.VERIFIED.value and _value(event.status) == CanonicalEventStatus.PENDING_REVIEW.value:
            event.status = CanonicalEventStatus.APPROVED.value
        event.last_updated_at = _now()
        case.state, case.closed_by, case.closed_at = "published", user.username, _now()
        _audit(
            session, "CanonicalEvent", event.id, user, case.previous_verification, case.decision, "SET_VERIFICATION",
            f"Case {case.id}, {len(proofs)} proof(s): {case.reason}",
        )
        session.add(OutboxEvent(
            id=uuid.uuid4(), aggregate_type=AggregateType.CANONICAL_EVENT, aggregate_id=str(event.id), event_type="STATE_CHANGED",
            payload={
                "title": event.title, "summary": event.summary, "status": _value(event.status), "verification_status": case.decision,
                "reviewer_id": user.username, "role": user.role.value, "last_updated_at": event.last_updated_at.isoformat(),
            },
            status=OutboxEventStatus.PENDING, created_at=_now(),
        ))
        session.commit()
        return _case_json(case)


@router.post("/cases/{case_id}/withdraw")
def withdraw_case(case_id: uuid.UUID, user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    with sync_db_context() as session:
        case = _open_case(session, case_id, user)
        case.state, case.closed_by, case.closed_at = "withdrawn", user.username, _now()
        session.commit()
        return _case_json(case)
