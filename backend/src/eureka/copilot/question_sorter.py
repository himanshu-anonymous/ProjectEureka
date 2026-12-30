"""Pick the kind of a question that no keyword rule recognised.

A small linear layer, trained by ``scripts/train_question_sorter.py``, reads the sentence embedding the ML worker
already produces. It only chooses which tool runs. Districts and access are still checked by the tool itself.
"""

import json
import logging
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eureka.core.celery_app import celery_app

logger = logging.getLogger(__name__)

SURE_ENOUGH = 0.6
TIMEOUT_SECONDS = 1.5


@lru_cache(maxsize=1)
def _weights() -> Optional[Dict[str, Any]]:
    folder = Path(os.getenv("QUESTION_SORTER_DIR", "/models/question_sorter"))
    try:
        weights = json.loads((folder / "sorter.json").read_text(encoding="utf-8"))
        manifest = json.loads((Path(os.getenv("EMBEDDINGS_MODEL_DIR", "/models/embeddings")) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if weights["embedding_model"] != manifest["sha256"]["model.onnx"]:
        logger.warning("The question sorter was trained on another embedding model and is off.")
        return None
    return weights


def classify(vector: Sequence[float], weights: Dict[str, Any]) -> Tuple[str, float]:
    """The most likely label and its probability."""
    scores = [sum(w * v for w, v in zip(row, vector)) + bias for row, bias in zip(weights["weights"], weights["bias"])]
    highest = max(scores)
    powers = [math.exp(score - highest) for score in scores]
    best = scores.index(highest)
    return weights["labels"][best], powers[best] / sum(powers)


@celery_app.task(name="eureka.copilot.question_sorter.sort_question_task")
def sort_question_task(query: str) -> Optional[List[Any]]:
    from eureka.copilot.evidence_index import embed_query_local_onnx_task

    weights = _weights()
    return list(classify(embed_query_local_onnx_task(query), weights)) if weights else None


def sort_question(query: str) -> Optional[str]:
    """The kind of question, or None when the sorter is off, busy or unsure."""
    from eureka.processor.onnx_reranker import dispatch_ml_task

    try:
        found = dispatch_ml_task(sort_question_task, TIMEOUT_SECONDS, args=[query])
    except Exception as exc:
        logger.info("Question sorter skipped: %s", type(exc).__name__)
        return None
    return found[0] if found and found[1] >= SURE_ENOUGH else None
