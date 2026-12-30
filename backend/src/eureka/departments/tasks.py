"""Tags new stories with departments."""

import logging
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from sqlalchemy import delete, exists, select
from sqlalchemy.dialects import postgresql, sqlite

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.departments.tagger import TAGGER_VERSION, department_codes, tag_story
from eureka.models.orm import (
    FACT_CHECK_BINDING, OFFICER_REPORT_BINDING, UNKNOWN_DEPARTMENT, CanonicalEvent, EventSourceLink, StoryDepartment,
)

logger = logging.getLogger("eureka.departments.tasks")

RECENT_DAYS = 7
STORIES_A_RUN = 500


def tag_batch(session: Any, since: datetime, limit: int, *, offset: int = 0, dry_run: bool = False) -> Dict[str, Any]:
    """Tag the newest stories without a tag from this version of the tagger, and count what was found. The caller commits."""
    tagged = exists().where(StoryDepartment.canonical_event_id == CanonicalEvent.id, StoryDepartment.tagger_version == TAGGER_VERSION)
    claims = exists().where(
        EventSourceLink.canonical_event_id == CanonicalEvent.id, EventSourceLink.bound_by.in_((FACT_CHECK_BINDING, OFFICER_REPORT_BINDING)),
    )
    stories = session.execute(
        select(CanonicalEvent.id, CanonicalEvent.title, CanonicalEvent.summary)
        .where(CanonicalEvent.first_detected_at >= since, ~tagged, ~claims)
        .order_by(CanonicalEvent.first_detected_at.desc(), CanonicalEvent.id).limit(limit).offset(offset)
    ).all()
    found: Counter = Counter()
    rows: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for story_id, title, summary in stories:
        tags = tag_story(title, summary) or [(UNKNOWN_DEPARTMENT, "", None)]
        found.update(department_codes(tags))
        rows += [
            {
                "id": uuid.uuid4(), "canonical_event_id": story_id, "department_code": department, "scheme_code": scheme,
                "matched_text": text, "tagger_version": TAGGER_VERSION, "tagged_at": now,
            }
            for department, scheme, text in tags
        ]
    if rows and not dry_run:
        session.execute(delete(StoryDepartment).where(
            StoryDepartment.canonical_event_id.in_([story.id for story in stories]), StoryDepartment.tagger_version != TAGGER_VERSION,
        ))
        # Another worker may have tagged the same story a moment ago
        insert = (sqlite if session.get_bind().dialect.name == "sqlite" else postgresql).insert
        session.execute(insert(StoryDepartment).on_conflict_do_nothing(
            index_elements=["canonical_event_id", "department_code", "scheme_code"],
        ), rows)
    return {"stories": len(stories), "found": found}


@celery_app.task(name="eureka.departments.tasks.tag_new_stories_task")
def tag_new_stories_task() -> Dict[str, Any]:
    if not get_settings().DEPARTMENT_TAGS_ENABLED:
        return {"status": "disabled"}
    with sync_db_context() as session:
        result = tag_batch(session, datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS), STORIES_A_RUN)
        session.commit()
    unknown = result["found"][UNKNOWN_DEPARTMENT]
    logger.info("Tagged %s stories with departments, %s of them unknown", result["stories"], unknown)
    return {"status": "success", "stories": result["stories"], "unknown": unknown}
