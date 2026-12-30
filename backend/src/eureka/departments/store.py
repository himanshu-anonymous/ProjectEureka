"""Reads the department tags of stories."""

import uuid
from collections import defaultdict
from typing import Any, Dict, Iterable, List

from sqlalchemy import select

from eureka.models.orm import UNKNOWN_DEPARTMENT, StoryDepartment


def departments_of(session: Any, story_ids: Iterable[str]) -> Dict[str, List[str]]:
    """Department codes for each story id. Untagged stories are missing, and stories about no department have an empty list."""
    found: Dict[str, List[str]] = defaultdict(list)
    ids = [uuid.UUID(str(story_id)) for story_id in story_ids]
    for start in range(0, len(ids), 1000):
        rows = session.execute(
            select(StoryDepartment.canonical_event_id, StoryDepartment.department_code)
            .where(StoryDepartment.canonical_event_id.in_(ids[start:start + 1000])).distinct()
        )
        for story_id, code in rows:
            found[str(story_id)].extend([] if code == UNKNOWN_DEPARTMENT else [code])
    return dict(found)
