"""Drafts the department briefs that are due."""

import logging
from typing import Any, Dict

from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings

logger = logging.getLogger("eureka.briefs")


@celery_app.task(name="eureka.briefs.tasks.draft_due_briefs_task")
def draft_due_briefs_task() -> Dict[str, Any]:
    if not get_settings().DEPARTMENT_BRIEFS_ENABLED:
        return {"status": "disabled"}
    from eureka.briefs.build import draft_due

    result = draft_due()
    if result["status"] != "completed" or result["skipped"]:
        logger.warning("Department briefs: %s", result)
    return result
