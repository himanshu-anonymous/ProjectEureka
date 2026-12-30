"""Department press briefs. A state administrator reviews each one before it may be shared.

A brief holds statewide and unverified news, so every route is for state administrators only.
"""

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from eureka.api.auth import TokenData, require_roles
from eureka.briefs.build import DEPARTMENT_NAMES, DISTRICT_NAMES, NewsUnavailable, News, day_text, draft_brief, one_line, window
from eureka.copilot.records import IST, _today
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.models.enums import UserRole
from eureka.models.orm import DepartmentBrief, HumanReviewAction

router = APIRouter(prefix="/api/v1/briefs", tags=["Department Briefs"])

PAGE = 20
STATE_ADMIN = require_roles([UserRole.DG_STATE_ADMIN])


class Review(BaseModel):
    decision: Literal["approve", "reject"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    # The collected_until of the draft the reviewer read, so a refreshed one is not approved unread.
    seen: str


class DraftRequest(BaseModel):
    department_code: str
    period: Literal["daily", "weekly"]


def _is_demo(user: TokenData) -> bool:
    return user.username.lower() in {name.strip().lower() for name in get_settings().DEMO_ACCOUNTS.split(",")}


def _moment(value: Optional[datetime]) -> Optional[str]:
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat() if value else None


def _summary(brief: DepartmentBrief) -> Dict[str, Any]:
    name_en, name_mr = DEPARTMENT_NAMES.get(brief.department_code, (brief.department_code, brief.department_code))
    return {
        "id": str(brief.id), "department_code": brief.department_code, "department_en": name_en, "department_mr": name_mr,
        "period": brief.period, "start_date": brief.start_date.isoformat(), "end_date": brief.end_date.isoformat(),
        "status": brief.status, "created_at": _moment(brief.created_at), "reviewed_by": brief.reviewed_by,
        "reviewed_at": _moment(brief.reviewed_at),
    }


def _full(brief: DepartmentBrief, user: TokenData) -> Dict[str, Any]:
    return {
        **_summary(brief), "content": brief.content, "review_note": brief.review_note,
        "can_review": brief.status == "draft" and not _is_demo(user),
        "districts": {code: {"en": en, "mr": mr} for code, (en, mr) in DISTRICT_NAMES.items()},
    }


def _get(session: Any, brief_id: uuid.UUID, lock: bool = False) -> DepartmentBrief:
    brief = session.get(DepartmentBrief, brief_id, with_for_update=lock)
    if brief is None:
        raise HTTPException(status_code=404, detail="Brief not found.")
    return brief


@router.get("")
def list_briefs(
    period: Optional[Literal["daily", "weekly"]] = None,
    department: Optional[str] = Query(default=None, max_length=50),
    status: Optional[Literal["draft", "approved", "rejected"]] = None,
    page: int = Query(default=1, ge=1, le=1000),
    user: TokenData = Depends(STATE_ADMIN),
) -> Dict[str, Any]:
    stmt = select(DepartmentBrief).options(defer(DepartmentBrief.content, raiseload=True))
    for column, value in ((DepartmentBrief.period, period), (DepartmentBrief.department_code, department), (DepartmentBrief.status, status)):
        if value:
            stmt = stmt.where(column == value)
    stmt = stmt.order_by(DepartmentBrief.start_date.desc(), DepartmentBrief.period, DepartmentBrief.department_code)
    with sync_db_context() as session:
        briefs = session.scalars(stmt.offset((page - 1) * PAGE).limit(PAGE + 1)).all()
        return {
            "enabled": get_settings().DEPARTMENT_BRIEFS_ENABLED, "items": [_summary(brief) for brief in briefs[:PAGE]],
            "page": page, "has_next": len(briefs) > PAGE, "can_draft": not _is_demo(user),
            "departments": [{"code": code, "en": en, "mr": mr} for code, (en, mr) in DEPARTMENT_NAMES.items()],
        }


@router.post("/draft")
def draft_now(body: DraftRequest, user: TokenData = Depends(STATE_ADMIN)) -> Dict[str, Any]:
    """Drafts yesterday's or last week's brief on demand, or says why it cannot."""
    if _is_demo(user):
        raise HTTPException(status_code=403, detail="The demonstration account cannot draft a brief.")
    if body.department_code not in DEPARTMENT_NAMES:
        raise HTTPException(status_code=422, detail="Unknown department.")
    start, end = window(body.period, _today())
    try:
        outcome = draft_brief(News(), body.department_code, body.period, start, end, redraft_rejected=True)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="This brief is being drafted right now. Try again.") from exc
    except NewsUnavailable as exc:
        raise HTTPException(status_code=503, detail="Collected news is currently unavailable.") from exc
    return {"drafted": outcome["reason"] is None, "start_date": start.isoformat(), "end_date": end.isoformat(), **outcome}


@router.get("/{brief_id}")
def get_brief(brief_id: uuid.UUID, user: TokenData = Depends(STATE_ADMIN)) -> Dict[str, Any]:
    with sync_db_context() as session:
        return _full(_get(session, brief_id), user)


@router.post("/{brief_id}/review")
def review_brief(brief_id: uuid.UUID, body: Review, user: TokenData = Depends(STATE_ADMIN)) -> Dict[str, Any]:
    if _is_demo(user):
        raise HTTPException(status_code=403, detail="The demonstration account cannot approve or reject a brief.")
    if body.decision == "reject" and len(body.note) < 5:
        raise HTTPException(status_code=422, detail="Say why the brief is rejected (at least 5 characters).")
    with sync_db_context() as session:
        brief = _get(session, brief_id, lock=True)
        if brief.status != "draft":
            raise HTTPException(status_code=409, detail="Someone already reviewed this brief.")
        if body.seen != brief.content["collected_until"]:
            raise HTTPException(status_code=409, detail="This draft was refreshed after you opened it. Read it again.")
        brief.status = "approved" if body.decision == "approve" else "rejected"
        brief.reviewed_by, brief.reviewed_at, brief.review_note = user.username, datetime.now(timezone.utc), one_line(body.note) or None
        session.add(HumanReviewAction(
            id=uuid.uuid4(), entity_type="DepartmentBrief", entity_id=brief.id, reviewer_id=user.username, role=user.role,
            previous_state="draft", new_state=brief.status, action_taken="REVIEW_BRIEF", comments=brief.review_note,
            created_at=brief.reviewed_at,
        ))
        session.commit()
        return _full(brief, user)


def _plain_text(brief: DepartmentBrief, language: str) -> str:
    content, mr = brief.content, language == "mr"

    def say(en: str, marathi: str) -> str:
        return marathi if mr else en

    def place(code: Optional[str]) -> str:
        return DISTRICT_NAMES[code][1 if mr else 0] if code in DISTRICT_NAMES else say("district not known", "जिल्हा माहीत नाही")

    def listed(heading: str, stories: list) -> list:
        lines = ["", heading]
        for story in stories:
            mark = "" if story["verified"] else say("[Unverified] ", "[पडताळणी न झालेली] ")
            facts = ", ".join(filter(None, (story["outlet"], day_text(datetime.fromisoformat(story["date"]).date(), language), place(story["district_code"]))))
            lines.append(f"- {mark}{story['title']} ({facts})")
            if story["source_url"]:
                lines.append(f"  {story['source_url']}")
        return lines

    days = day_text(brief.start_date, language)
    if brief.end_date != brief.start_date:
        days = f"{days} – {day_text(brief.end_date, language)}"
    name = DEPARTMENT_NAMES.get(brief.department_code, (brief.department_code,) * 2)[1 if mr else 0]
    collected = datetime.fromisoformat(content["collected_until"]).astimezone(IST)
    lines = [
        f"{say('Press brief', 'माध्यम सारांश')}: {name}", days,
        f"{say('News collected until', 'या वेळेपर्यंत गोळा झालेल्या बातम्या')}: {day_text(collected.date(), language)}, {collected:%H:%M}",
        f"{say('Approved by', 'मंजूर करणारे')}: {one_line(brief.reviewed_by)}", "",
        *(sentence[language] for sentence in content["sentences"]),
    ]
    if content["districts"]:
        lines += ["", say("Districts with the most stories", "सर्वाधिक बातम्या असलेले जिल्हे")] + [
            f"- {place(row['district_code'])}: {row['total']} ({say('negative', 'नकारात्मक')} {row['negative']})" for row in content["districts"]
        ]
    if content["worst"]:
        lines += listed(say("Most negative stories", "सर्वाधिक नकारात्मक बातम्या"), content["worst"])
    if content["best"]:
        lines += listed(say("Most positive stories", "सर्वाधिक सकारात्मक बातम्या"), content["best"])
    if not content["worst"] and not content["best"]:
        current = [story for story in content["stories"] if content["start"] <= story["date"] <= content["end"]]
        lines += listed(say("Latest stories", "अलीकडील बातम्या"), current[:10])
    if untagged := content["totals"]["untagged_in_period"]:
        lines += ["", say(
            f"News from this period not yet sorted by department, so possibly missing here: {untagged}",
            f"या कालावधीतील विभागानुसार अजून न लावलेल्या (त्यामुळे येथे नसू शकणाऱ्या) बातम्या: {untagged}",
        )]
    return "\n".join(lines) + "\n"


@router.get("/{brief_id}/text", response_class=PlainTextResponse)
def brief_text(brief_id: uuid.UUID, lang: Literal["en", "mr"] = "en", user: TokenData = Depends(STATE_ADMIN)) -> str:
    """An approved brief as plain text, ready to paste."""
    with sync_db_context() as session:
        brief = _get(session, brief_id)
        if brief.status != "approved":
            raise HTTPException(status_code=409, detail="Only an approved brief may be shared.")
        return _plain_text(brief, lang)
