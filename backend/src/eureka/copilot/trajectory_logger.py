"""Opt-in PII-Scrubbed RSI Trajectory Logger for Open UI Copilot."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from eureka.copilot.config import get_copilot_settings
from eureka.processor.guardrails import MlPolicyGuardrail

logger = logging.getLogger("eureka.copilot.trajectory_logger")

_DEFAULT_TRAJECTORY_PATH = Path("artifacts") / "copilot_trajectories.jsonl"


def _is_enabled() -> bool:
    env_val = os.getenv("COPILOT_TRAJECTORY_LOG_ENABLED")
    if env_val is not None:
        return env_val.strip().lower() in ("1", "true", "yes", "on")
    try:
        return bool(get_copilot_settings().COPILOT_TRAJECTORY_LOG_ENABLED)
    except Exception:
        return False


def _resolve_log_path() -> Path:
    env_path = os.getenv("COPILOT_TRAJECTORY_LOG_PATH")
    if env_path and env_path.strip():
        return Path(env_path.strip())
    try:
        cfg_path = get_copilot_settings().COPILOT_TRAJECTORY_LOG_PATH
        if cfg_path and str(cfg_path).strip():
            return Path(str(cfg_path).strip())
    except Exception:
        pass
    return _DEFAULT_TRAJECTORY_PATH


def log_trajectory(
    *,
    query: str,
    role: str,
    scope: str,
    plan: Dict[str, Any],
    tools_called: Sequence[str],
    hybrid_citations: Sequence[Dict[str, Any]],
    response: str,
    latency_ms: float,
    validation_status: str,
    policy_version: Optional[str] = None,
    policy_checks_passed: Optional[bool] = None,
    guardrail_interventions: Optional[Sequence[str]] = None,
    reranker_used: Optional[bool] = None,
    reranker_model: Optional[str] = None,
) -> Optional[Path]:
    """Write a single PII-scrubbed JSONL trajectory entry when enabled.

    Never raises: any I/O or serialization issue is logged and swallowed so a
    copilot query is never failed by telemetry.
    """
    try:
        if not _is_enabled():
            return None

        scrubbed_query, _ = MlPolicyGuardrail.scrub_pii(query or "")
        scrubbed_response, _ = MlPolicyGuardrail.scrub_pii(response or "")

        record: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "query": scrubbed_query,
            "role": str(role or ""),
            "scope": str(scope or ""),
            "plan": plan if isinstance(plan, dict) else {"plan": plan},
            "tools_called": [str(t) for t in (tools_called or [])],
            "hybrid_citations": list(hybrid_citations or []),
            "response": scrubbed_response,
            "latency_ms": round(float(latency_ms or 0.0), 2),
            "validation_status": str(validation_status or ""),
        }
        if policy_version is not None:
            record["policy_version"] = str(policy_version)
        if policy_checks_passed is not None:
            record["policy_checks_passed"] = bool(policy_checks_passed)
        if guardrail_interventions is not None:
            record["guardrail_interventions"] = [str(i) for i in guardrail_interventions]
        if reranker_used is not None:
            record["reranker_used"] = bool(reranker_used)
        if reranker_model is not None:
            record["reranker_model"] = str(reranker_model)

        out_path = _resolve_log_path()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        return out_path
    except Exception as exc:
        logger.debug("Trajectory logger skipped due to non-fatal error: %s", exc)
        return None
