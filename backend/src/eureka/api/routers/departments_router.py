"""How the press covers each department: story counts and tone, limited to the officer's own area.

Stories the tagger has not read yet are reported as untagged. Stories that name no department are reported as unknown.
"""

import logging
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from eureka.api.auth import TokenData, get_current_user
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DEPARTMENTS
from eureka.departments.schemes import SCHEME_NAMES
from eureka.departments.store import departments_of
from eureka.models.orm import StoryDepartment

logger = logging.getLogger("eureka.api.departments")

router = APIRouter(prefix="/api/v1/departments", tags=["Departments"])

ENOUGH = 5
STORIES = 30
# A share from a period that is mostly untagged would compare two different things
MOST_UNTAGGED = 0.2
Story = Dict[str, Any]


def _schemes_of(session: Any, story_ids: List[str]) -> List[Tuple[str, str, str]]:
    rows: List[Tuple[str, str, str]] = []
    ids = [uuid.UUID(story_id) for story_id in story_ids]
    for start in range(0, len(ids), 1000):
        rows += [
            (str(story_id), department, scheme) for story_id, department, scheme in session.execute(
                select(StoryDepartment.canonical_event_id, StoryDepartment.department_code, StoryDepartment.scheme_code)
                .where(StoryDepartment.canonical_event_id.in_(ids[start:start + 1000]), StoryDepartment.scheme_code != "")
            )
        ]
    return rows


def _tones(stories: List[Story]) -> Dict[str, int]:
    from eureka.copilot.news import TONES

    counts = Counter(story["tone"] for story in stories)
    return {"total": len(stories), **{tone: counts[tone] for tone in TONES}}


def _negative_share(tones: Dict[str, int]) -> Optional[float]:
    toned = tones["negative"] + tones["neutral"] + tones["positive"]
    return round(tones["negative"] / toned, 3) if toned >= ENOUGH else None


def _read(user: TokenData, days: int) -> Dict[str, Any]:
    from eureka.copilot.hybrid_retriever import resolve_allowed_districts
    from eureka.copilot.news import recent_news
    from eureka.copilot.records import _today
    from eureka.copilot.tools import CopilotPrincipal

    principal = CopilotPrincipal(username=user.username, role=user.role, district_code=user.district_code, division=user.division)
    denied = resolve_allowed_districts(principal)[1]
    if denied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=denied)
    end = _today()
    start = end - timedelta(days=days - 1)
    news = recent_news(principal, start, end)
    before = recent_news(principal, start - timedelta(days=days), start - timedelta(days=1))
    if news is None or before is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Collected news is currently unavailable.")
    try:
        with sync_db_context() as session:
            codes = departments_of(session, [story["source_id"] for story in news + before])
            schemes = _schemes_of(session, [story["source_id"] for story in news])
    except Exception as exc:
        logger.warning("Department tags could not be read: %s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Department tags are currently unavailable.")
    return {"start": start, "end": end, "news": news, "before": before, "codes": codes, "schemes": schemes}


def _about(data: Dict[str, Any], period: str, code: str) -> List[Story]:
    return [story for story in data[period] if code in data["codes"].get(story["source_id"], [])]


def _untagged(data: Dict[str, Any], period: str) -> int:
    return sum(story["source_id"] not in data["codes"] for story in data[period])


def _department(data: Dict[str, Any], row: Tuple[str, str, str, int]) -> Dict[str, Any]:
    code, name_en, name_mr, _order = row
    tones = _tones(_about(data, "news", code))
    share = _negative_share(tones)
    comparable = _untagged(data, "before") <= MOST_UNTAGGED * len(data["before"])
    schemes = Counter(scheme for _story, department, scheme in data["schemes"] if department == code)
    return {
        "code": code, "name_en": name_en, "name_mr": name_mr, **tones, "enough": share is not None, "negative_share": share,
        "previous_negative_share": _negative_share(_tones(_about(data, "before", code))) if comparable else None,
        "schemes": [
            {"code": scheme, "name_en": SCHEME_NAMES.get(scheme, (scheme, scheme))[0], "name_mr": SCHEME_NAMES.get(scheme, (scheme, scheme))[1], "total": total}
            for scheme, total in schemes.most_common()
        ],
    }


def _period(data: Dict[str, Any]) -> Dict[str, Any]:
    known = [data["codes"].get(story["source_id"]) for story in data["news"]]
    return {
        "start": data["start"].isoformat(), "end": data["end"].isoformat(), "as_of": datetime.now(timezone.utc).isoformat(),
        "tagging_enabled": get_settings().DEPARTMENT_TAGS_ENABLED,
        "tagged": sum(bool(codes) for codes in known), "untagged": _untagged(data, "news"), "previous_untagged": _untagged(data, "before"),
        "unknown": sum(codes == [] for codes in known),
    }


@router.get("")
def list_departments(days: int = Query(30, ge=1, le=90), current_user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    data = _read(current_user, days)
    departments = [_department(data, row) for row in DEPARTMENTS]
    return {**_period(data), "departments": sorted(departments, key=lambda item: -item["total"])}


@router.get("/{code}")
def get_department(code: str, days: int = Query(30, ge=1, le=90), current_user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    row = next((row for row in DEPARTMENTS if row[0] == code.upper()), None)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="There is no such department.")
    data = _read(current_user, days)
    stories = _about(data, "news", row[0])
    by_day: Dict[date, List[Story]] = {data["start"] + timedelta(days=offset): [] for offset in range(days)}
    for story in stories:
        by_day.setdefault(date.fromisoformat(story["date"]), []).append(story)
    return {
        **_period(data), **_department(data, row),
        "by_day": [{"day": day.isoformat(), **_tones(items)} for day, items in sorted(by_day.items())],
        "stories": [
            {
                "id": story["source_id"], **{key: story[key] for key in ("title", "date", "district_code", "outlet", "tone", "verified")},
                "source_url": story["source_url"] if str(story["source_url"]).lower().startswith(("http://", "https://")) else None,
            }
            for story in stories[:STORIES]
        ],
    }
