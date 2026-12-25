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
def _reset_ml_dispatch_cooldown():
    """A failed dispatch in one test must not make the next one skip its fake worker."""
    yield
    reranker = sys.modules.get("eureka.processor.onnx_reranker")
    if reranker:
        reranker._cooldown_until.clear()
