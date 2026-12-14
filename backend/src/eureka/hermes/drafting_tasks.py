"""Celery tasks for database-backed Hermes drafting workflows."""

from typing import Any, Dict

from eureka.core.celery_app import celery_app
from eureka.hermes.agent_tools import tool_stage_dm_rebuttal


@celery_app.task(name="eureka.hermes.drafting_tasks.stage_dm_rebuttal")
def stage_dm_rebuttal_task(ticket_id: str, district_code: str, draft_text: str) -> Dict[str, Any]:
    """Persist a district-scoped draft for human review; this task cannot sign off."""
    if not ticket_id or not district_code or not draft_text.strip():
        raise ValueError("ticket_id, district_code, and non-empty draft_text are required.")
    return tool_stage_dm_rebuttal(ticket_id, district_code, draft_text)
