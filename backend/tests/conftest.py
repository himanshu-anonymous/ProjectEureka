"""Test fixtures and path initialization for Project EUREKA."""

import os
import sys
from pathlib import Path

import pytest

# Ensure Open UI Copilot is enabled by default during backend test execution
os.environ.setdefault("COPILOT_ENABLED", "true")

# Add project-eureka/src to sys.path
eureka_src = Path(__file__).resolve().parent.parent / "src"
if str(eureka_src) not in sys.path:
    sys.path.insert(0, str(eureka_src))


@pytest.fixture(autouse=True)
def _isolate_ml_dispatch(monkeypatch):
    """Tests fake the worker, not Redis, and must not inherit a cool-down from each other."""
    from eureka.processor import onnx_reranker

    monkeypatch.setattr(onnx_reranker, "_require_redis", lambda: None)
    onnx_reranker._dispatch_lanes.clear()
