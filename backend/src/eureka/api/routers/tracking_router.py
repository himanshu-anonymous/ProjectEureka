"""Before and After: press tone around an announcement an officer recorded."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, HttpUrl, StringConstraints
from sqlalchemy import select

from eureka.api.auth import TokenData, get_current_user
from eureka.api.routers.hermes_router import _allowed_district_codes
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DEPARTMENT_CODES_EN, DEPARTMENTS, DISTRICTS
from eureka.models.enums import UserRole
from eureka.models.orm import HumanReviewAction, TrackedAnnouncement

router = APIRouter(prefix="/api/v1/tracking", tags=["Before and After"])

OLDEST = timedelta(days=90)
LISTED = 50
# Older announcements are not listed, so that one request never reads more than a bounded period of news.
LISTED_FOR = timedelta(days=120)
MAX_LINK = 2048


class Announcement(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]
    announced_at: datetime
    window_days: Literal[3, 7, 14]
    department_code: Optional[str] = None
    district_code: Optional[str] = None
    source_url: Optional[HttpUrl] = None


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _is_demo(username: str) -> bool:
    return username.lower() in {name.strip().lower() for name in get_settings().DEMO_ACCOUNTS.split(",")}


def _may_remove(row: TrackedAnnouncement, user: TokenData) -> bool:
    if _is_demo(user.username):
        return row.created_by == user.username
    return user.role == UserRole.DG_STATE_ADMIN or row.created_by == user.username


def _item_json(row: TrackedAnnouncement, user: TokenData) -> dict[str, Any]:
    return {
        "id": str(row.id), "title": row.title, "announced_at": _aware(row.announced_at).isoformat(), "window_days": row.window_days,
        "department_code": row.department_code, "district_code": row.district_code, "source_url": row.source_url,
        "created_by": row.created_by, "sample": _is_demo(row.created_by), "can_remove": _may_remove(row, user),
    }


def _audit(session: Any, row: TrackedAnnouncement, user: TokenData, old: str, new: str, action: str) -> None:
    session.add(HumanReviewAction(
        id=uuid.uuid4(), entity_type="TrackedAnnouncement", entity_id=row.id, reviewer_id=user.username, role=user.role,
        previous_state=old, new_state=new, action_taken=action, comments=row.title, created_at=datetime.now(timezone.utc),
    ))


@router.get("")
def list_tracked(user: TokenData = Depends(get_current_user)) -> dict[str, Any]:
    """Announcements in the officer's area, each compared using only the news this officer may see."""
    from eureka.copilot.news import recent_news
    from eureka.copilot.records import _local_day, _today
    from eureka.copilot.tools import CopilotPrincipal
    from eureka.departments.store import departments_of
    from eureka.insights.tracking import periods, track

    allowed, today = _allowed_district_codes(user), _today()
    stmt = select(TrackedAnnouncement).where(
        TrackedAnnouncement.removed_at.is_(None), TrackedAnnouncement.announced_at >= datetime.now(timezone.utc) - LISTED_FOR,
    )
    if user.role != UserRole.DG_STATE_ADMIN:
        stmt = stmt.where(TrackedAnnouncement.district_code.in_(allowed))
    with sync_db_context() as session:
        rows = session.scalars(stmt.order_by(TrackedAnnouncement.announced_at.desc()).limit(LISTED)).all()

    items = []
    if rows:
        days = [_local_day(row.announced_at) for row in rows]
        spans = [periods(day, row.window_days) for day, row in zip(days, rows)]
        principal = CopilotPrincipal(username=user.username, role=user.role, district_code=user.district_code, division=user.division)
        news = recent_news(principal, min(before[0] for before, _ in spans), min(max(after[1] for _, after in spans), today), repeats=True)
        if news is None:
            raise HTTPException(status_code=503, detail="Collected news is currently unavailable.")
        tags: dict[str, list[str]] = {}
        if any(row.department_code for row in rows):
            with sync_db_context() as session:
                tags = departments_of(session, [item["source_id"] for item in news])
        items = [
            {**_item_json(row, user), **track(news, tags, day, row.window_days, row.district_code, row.department_code, today)}
            for row, day in zip(rows, days)
        ]
    return {
        "can_create": bool(allowed), "statewide": user.role == UserRole.DG_STATE_ADMIN,
        # recent_news() gives officers other than state administrators verified news only.
        "verified_only": user.role != UserRole.DG_STATE_ADMIN,
        "districts": [{"code": code, "name_en": en, "name_mr": mr} for code, _division, en, mr, *_ in DISTRICTS if code in allowed],
        "departments": [{"code": code, "name_en": en, "name_mr": mr} for code, en, mr, _order in DEPARTMENTS],
        "items": items,
    }


@router.post("", status_code=201)
def add_tracked(body: Announcement, user: TokenData = Depends(get_current_user)) -> dict[str, Any]:
    from eureka.copilot.records import IST

    now = datetime.now(timezone.utc)
    allowed = _allowed_district_codes(user)
    district = body.district_code or None
    if district is None and user.role != UserRole.DG_STATE_ADMIN:
        raise HTTPException(status_code=403, detail="Choose a district in your own area.")
    if district is not None and district not in allowed:
        raise HTTPException(status_code=403, detail="You can track announcements only for your own area.")
    if body.department_code and body.department_code not in DEPARTMENT_CODES_EN:
        raise HTTPException(status_code=422, detail="Unknown department.")
    link = str(body.source_url) if body.source_url else None
    if link and len(link) > MAX_LINK:
        raise HTTPException(status_code=422, detail="The link is too long.")
    # A time without a zone is what the officer read on an Indian clock.
    announced = body.announced_at if body.announced_at.tzinfo else body.announced_at.replace(tzinfo=IST)
    if not now - OLDEST <= announced <= now:
        raise HTTPException(status_code=422, detail="The announcement time must be within the last 90 days, not in the future.")
    with sync_db_context() as session:
        row = TrackedAnnouncement(
            id=uuid.uuid4(), title=body.title, announced_at=announced.astimezone(timezone.utc), window_days=body.window_days,
            department_code=body.department_code or None, district_code=district,
            source_url=link, created_by=user.username, created_at=now,
        )
        session.add(row)
        _audit(session, row, user, "none", "tracked", "TRACK_ANNOUNCEMENT")
        session.commit()
        return _item_json(row, user)


@router.delete("/{announcement_id}", status_code=204)
def remove_tracked(announcement_id: uuid.UUID, user: TokenData = Depends(get_current_user)) -> None:
    with sync_db_context() as session:
        row = session.get(TrackedAnnouncement, announcement_id, with_for_update=True)
        outside = row is not None and user.role != UserRole.DG_STATE_ADMIN and row.district_code not in _allowed_district_codes(user)
        if row is None or row.removed_at is not None or outside:
            raise HTTPException(status_code=404, detail="Announcement not found in your area.")
        if not _may_remove(row, user):
            raise HTTPException(status_code=403, detail="Only the officer who added it or a state administrator can remove it.")
        row.removed_at = datetime.now(timezone.utc)
        _audit(session, row, user, "tracked", "removed", "REMOVE_ANNOUNCEMENT")
        session.commit()
