"""Test fixtures and path initialization for Project EUREKA."""

import os
import sys
from pathlib import Path

import pytest

# Ensure Open UI Copilot is enabled by default during backend test execution
os.environ.setdefault("COPILOT_ENABLED", "true")

# Make eureka and evals importable from any working directory
backend_dir = Path(__file__).resolve().parent.parent
for path in (backend_dir, backend_dir / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


@pytest.fixture
def scored_districts(monkeypatch):
    """Give every district a score, for tests of charts that need one."""
    from eureka.copilot import tools
    from eureka.hermes import agent_tools

    monkeypatch.setattr(
        tools,
        "tool_query_all_36_districts",
        lambda division=None, include_metrics=True, sort_by="composite_index": agent_tools._query_36_districts_from_csv(division, sort_by),
    )


@pytest.fixture(autouse=True)
def _isolate_ml_dispatch(monkeypatch):
    """Tests fake the worker, not Redis, and must not inherit a cool-down from each other."""
    from eureka.processor import onnx_reranker

    monkeypatch.setattr(onnx_reranker, "_require_redis", lambda: None)
    onnx_reranker._dispatch_lanes.clear()
