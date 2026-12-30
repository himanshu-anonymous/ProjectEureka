"""Officers tag 200 headlines by hand, without seeing the program's tags, to measure how often it is right.

The headlines are drawn from stories collected after the tone model was trained, so none of them were used to train it.
"""

import os
import random
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from eureka.api.auth import TokenData, get_current_user, require_roles
from eureka.api.routers import verification_router as desk
from eureka.core.database import sync_db_context
from eureka.core.reference_data import CODE_OF_PLACE, VALID_DISTRICT_CODES
from eureka.models.enums import UserRole
from eureka.models.orm import MAHASAMVAD_BINDING, CanonicalEvent, EventSourceLink, HeadlineCheck, NormalizedRecord, RawEvent

router = APIRouter(prefix="/api/v1/verification/headline-checks", tags=["Headline Checks"])

SAMPLE_SIZE = 200
# The model trained at this moment had already seen every earlier headline.
TRAINED_AT = datetime.fromisoformat(os.getenv("TONE_MODEL_TRAINED_AT", "2026-12-26T16:00:00+00:00"))
OPPOSITE = {("negative", "positive"), ("positive", "negative")}


class Answer(BaseModel):
    district: str
    tone: Literal["negative", "neutral", "positive", "unsure"]

    @field_validator("district")
    @classmethod
    def known_place(cls, value: str) -> str:
        if value not in VALID_DISTRICT_CODES and value not in ("state", "outside", "unsure"):
            raise ValueError("Unknown district.")
        return value


def _checker(session: Any, user: TokenData) -> None:
    """Unverified news from the whole state is for state-level verification officers only."""
    desk._require_officer(session, user)
    if user.role != UserRole.DG_STATE_ADMIN:
        raise HTTPException(status_code=403, detail="Only state-level verification officers can check headlines.")


def _fresh_stories() -> Any:
    """Collected news the model was not trained on, one row per story."""
    return (
        select(CanonicalEvent.id, CanonicalEvent.district_code, CanonicalEvent.sentiment_label, CanonicalEvent.sentiment_score)
        .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(
            CanonicalEvent.sentiment_label.is_not(None), EventSourceLink.bound_by != MAHASAMVAD_BINDING,
            RawEvent.raw_metadata["ingested_via"].as_string() == "rss_connector",
        )
        .group_by(CanonicalEvent.id, CanonicalEvent.district_code, CanonicalEvent.sentiment_label, CanonicalEvent.sentiment_score)
        # A story also reported before the cutoff was seen in training, even if another outlet repeated it later.
        .having(func.min(RawEvent.ingested_at) > TRAINED_AT)
    )


def _shown_tone(label: Any, score: Optional[float]) -> str:
    """The tone officers see on screen, where a weak tag counts as neutral."""
    from eureka.copilot.news import MIN_TONE_STRENGTH

    tone = str(desk._value(label)).lower()
    return tone if tone == "neutral" or abs(score or 0) >= MIN_TONE_STRENGTH else "neutral"


def _share(right: int, total: int) -> Optional[int]:
    return round(100 * right / total) if total else None


def accuracy(checks: List[HeadlineCheck]) -> Dict[str, Any]:
    """How often the program agreed with the officer. Headlines the officer was unsure about are left out."""
    toned = [check for check in checks if check.tone != "unsure"]
    placed = [check for check in checks if check.district != "unsure"]
    named = [check for check in placed if check.program_district]
    in_district = [check for check in placed if check.district in VALID_DISTRICT_CODES]
    return {
        "tone": {
            "checked": len(toned), "right": _share(sum(check.tone == check.program_tone for check in toned), len(toned)),
            "opposite": sum((check.tone, check.program_tone) in OPPOSITE for check in toned),
        },
        "district": {
            "checked": len(placed), "named": len(named),
            "right_when_named": _share(sum(check.district == check.program_district for check in named), len(named)),
            "found": _share(sum(check.district == check.program_district for check in in_district), len(in_district)),
        },
    }


@router.get("")
def progress(user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    """The next headline to check. The result appears only once every headline is checked."""
    with sync_db_context() as session:
        _checker(session, user)
        checks = session.scalars(select(HeadlineCheck).order_by(HeadlineCheck.position)).all()
        done = [check for check in checks if check.checked_at]
        answer: Dict[str, Any] = {"total": len(checks), "done": len(done), "size": SAMPLE_SIZE, "next": None, "result": None}
        if not checks:
            answer["available"] = session.scalar(select(func.count()).select_from(_fresh_stories().subquery()))
        elif len(done) == len(checks):
            answer["result"] = {
                **accuracy(done), "finished_at": desk._aware(max(check.checked_at for check in done)).isoformat(),
                "checked_by": len({check.checked_by for check in done}),
            }
        else:
            waiting = next(check for check in checks if not check.checked_at)
            event = session.get(CanonicalEvent, waiting.event_id)
            source = desk._sources(session, [event.id]).get(event.id, {})
            answer["next"] = {
                "id": str(event.id), "title": event.title, "summary": event.summary[:600], "outlet": source.get("outlet"),
                "source_url": source.get("url"), "published_at": desk._aware(event.first_detected_at).isoformat(),
            }
        return answer


@router.post("", status_code=201)
def draw_sample(user: TokenData = Depends(require_roles([UserRole.DG_STATE_ADMIN]))) -> Dict[str, int]:
    """Draw the 200 headlines at random, once."""
    with sync_db_context() as session:
        _checker(session, user)
        if session.scalar(select(func.count()).select_from(HeadlineCheck)):
            raise HTTPException(status_code=409, detail="The headlines are already chosen.")
        stories = session.execute(_fresh_stories()).all()
        if len(stories) < SAMPLE_SIZE:
            raise HTTPException(status_code=409, detail=f"Only {len(stories)} new headlines so far. {SAMPLE_SIZE} are needed.")
        for position, story in enumerate(random.sample(stories, SAMPLE_SIZE), start=1):
            session.add(HeadlineCheck(
                event_id=story.id, position=position, program_district=CODE_OF_PLACE.get(story.district_code),
                program_tone=_shown_tone(story.sentiment_label, story.sentiment_score), drawn_by=user.username,
            ))
        try:
            session.commit()
        except IntegrityError:
            raise HTTPException(status_code=409, detail="The headlines are already chosen.") from None
    return {"total": SAMPLE_SIZE}


@router.post("/{event_id}")
def save_answer(event_id: uuid.UUID, body: Answer, user: TokenData = Depends(get_current_user)) -> Dict[str, str]:
    """Save an answer. An officer may correct their own until all are done."""
    with sync_db_context() as session:
        _checker(session, user)
        check = session.get(HeadlineCheck, event_id, with_for_update=True)
        if check is None:
            raise HTTPException(status_code=404, detail="This headline is not in the sample.")
        if check.checked_by and check.checked_by != user.username:
            raise HTTPException(status_code=409, detail="Another officer has already checked this headline.")
        if not session.scalar(select(func.count()).select_from(HeadlineCheck).where(HeadlineCheck.checked_at.is_(None))):
            raise HTTPException(status_code=409, detail="The check is finished, so answers can no longer change.")
        check.district, check.tone, check.checked_by, check.checked_at = body.district, body.tone, user.username, datetime.now(timezone.utc)
        session.commit()
    return {"id": str(event_id)}
