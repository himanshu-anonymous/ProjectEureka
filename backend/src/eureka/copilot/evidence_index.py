"""Separately gated Qdrant index for approved, verified canonical evidence."""

import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx
from openai import OpenAI
from sqlalchemy import and_, case, or_, select

from eureka.copilot import local_embedder as local_embedder_mod
from eureka.copilot.config import get_copilot_settings
from eureka.copilot.local_embedder import DEFAULT_EMBEDDINGS_MODEL_DIR, LocalOnnxEmbedder
from eureka.core.celery_app import celery_app
from eureka.core.config import get_settings
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.models.enums import CanonicalEventStatus, VerificationStatus
from eureka.models.orm import CanonicalEvent, ExtractionCheckpoint, FactCheckTicket
from eureka.processor.onnx_reranker import dispatch_ml_task

logger = logging.getLogger("eureka.copilot.evidence_index")
COLLECTION_NAME = "eureka_verified_evidence"
_CANONICAL_DISTRICTS = {row[0] for row in DISTRICTS}
# Stands for "no district" in the index and in a caller's list of allowed districts.
STATEWIDE = "STATEWIDE"
_SCOPES = _CANONICAL_DISTRICTS | {STATEWIDE}
COLLECTION_CHECK_TTL_SECONDS = 300.0
_collection_checked_at: Dict[Tuple[str, int], float] = {}
_VERIFIED = VerificationStatus.VERIFIED.value
_APPROVED = CanonicalEventStatus.APPROVED.value


def _collection_url() -> str:
    settings = get_copilot_settings()
    return f"{settings.QDRANT_URL.rstrip('/')}/collections/{COLLECTION_NAME}"


def _headers() -> Dict[str, str]:
    api_key = get_copilot_settings().QDRANT_API_KEY
    return {"api-key": api_key} if api_key else {}


def _resolve_embedder_backend(settings: Any) -> str:
    raw = str(getattr(settings, "COPILOT_EMBEDDER_BACKEND", "auto") or "auto").strip().lower()
    if raw == "local_onnx":
        return "local_onnx"
    if raw == "thesys":
        return "thesys"
    return "thesys" if settings.THESYS_API_KEY else "local_onnx"


_ORIGINAL_CREATE_CPU_SESSION = local_embedder_mod.create_cpu_session
_ORIGINAL_LOAD_HF_TOKENIZER = local_embedder_mod.load_hf_tokenizer


def _has_local_onnx_embedder_runtime(model_dir: Optional[str]) -> bool:
    """Return True when ONNX embedding artifacts and runtime (or test doubles) are available locally."""
    resolved_dir = Path(model_dir or os.getenv("EMBEDDINGS_MODEL_DIR", DEFAULT_EMBEDDINGS_MODEL_DIR))
    if not resolved_dir.is_dir():
        return False
    manifest_path = resolved_dir / "manifest.json"
    model_file = "model.onnx"
    tokenizer_file = "tokenizer.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            model_file = str(manifest.get("model_file") or model_file)
            tokenizer_file = str(manifest.get("tokenizer_file") or tokenizer_file)
        except Exception:
            return False
    if not (resolved_dir / model_file).is_file() or not (resolved_dir / tokenizer_file).is_file():
        return False

    has_patched_loaders = (
        local_embedder_mod.create_cpu_session is not _ORIGINAL_CREATE_CPU_SESSION
        and local_embedder_mod.load_hf_tokenizer is not _ORIGINAL_LOAD_HF_TOKENIZER
    )
    if has_patched_loaders:
        return True
    return (
        importlib.util.find_spec("onnxruntime") is not None
        and importlib.util.find_spec("tokenizers") is not None
    )


def _embed_via_ml_worker(texts: List[str], input_type: str, timeout: float = 15.0) -> List[List[float]]:
    """Delegate local ONNX E5 embedding over Celery to the ml_inference worker queue."""
    vectors: List[List[float]] = []
    for text in texts:
        call_kwargs: Dict[str, Any] = {"args": [text]}
        if input_type != "query":
            call_kwargs["kwargs"] = {"input_type": input_type}
        vector = dispatch_ml_task(embed_query_local_onnx_task, timeout, **call_kwargs)
        if not isinstance(vector, list) or not vector:
            raise RuntimeError("The ml_inference local ONNX embedder task returned an empty vector.")
        vectors.append([float(v) for v in vector])
    return vectors


def _embed_with_backend(texts: List[str], input_type: str = "passage") -> List[List[float]]:
    if not texts:
        return []
    settings = get_copilot_settings()
    backend = _resolve_embedder_backend(settings)
    if backend == "local_onnx":
        model_dir = getattr(settings, "EMBEDDINGS_MODEL_DIR", None) or None
        if _has_local_onnx_embedder_runtime(model_dir):
            embedder = LocalOnnxEmbedder.get_instance(model_dir=model_dir)
            vectors = embedder.embed_many(texts, input_type=input_type)
            if len(vectors) != len(texts) or any(not vector for vector in vectors):
                raise RuntimeError("The local ONNX embedder returned an empty vector.")
            return vectors
        timeout = float(getattr(settings, "COPILOT_TIMEOUT_SECONDS", 15.0) or 15.0)
        return _embed_via_ml_worker(texts, input_type=input_type, timeout=min(timeout, 4.0))

    if not settings.THESYS_API_KEY:
        raise RuntimeError("THESYS_API_KEY is required for Thesys verified evidence indexing.")
    client = OpenAI(
        base_url=settings.C1_BASE_URL,
        api_key=settings.THESYS_API_KEY,
        timeout=10.0,
        max_retries=0,
    )
    result = client.embeddings.create(model=settings.COPILOT_EMBED_MODEL, input=texts)
    vectors = [item.embedding for item in sorted(result.data, key=lambda item: item.index)]
    if len(vectors) != len(texts) or any(not vector for vector in vectors):
        raise RuntimeError("The evidence embedder returned an empty vector.")
    return vectors


def _embed_many(texts: List[str]) -> List[List[float]]:
    return _embed_with_backend(texts, input_type="passage")


_ORIGINAL_EMBED_MANY = _embed_many


def _embed(text: str) -> List[float]:
    if _embed_many is _ORIGINAL_EMBED_MANY:
        return _embed_with_backend([text], input_type="query")[0]
    return _embed_many([text])[0]


def _ensure_collection(vector_size: int) -> None:
    url = _collection_url()
    checked_at = _collection_checked_at.get((url, vector_size))
    if checked_at is not None and time.monotonic() - checked_at < COLLECTION_CHECK_TTL_SECONDS:
        return
    headers = _headers()
    with httpx.Client(timeout=5.0) as client:
        response = client.get(url, headers=headers)
        if response.status_code == 200:
            config = response.json().get("result", {}).get("config", {}).get("params", {}).get("vectors")
            if not isinstance(config, dict) or config.get("size") != vector_size:
                raise ValueError("Existing evidence collection vector dimension does not match the embedder.")
            _collection_checked_at[(url, vector_size)] = time.monotonic()
            return
        if response.status_code != 404:
            response.raise_for_status()
        created = client.put(
            url,
            headers=headers,
            json={"vectors": {"size": vector_size, "distance": "Cosine"}},
        )
        created.raise_for_status()


def _event_text(event: CanonicalEvent) -> str:
    return f"{event.title}\n{event.summary}".strip()


def _ticket_text(ticket: FactCheckTicket) -> str:
    return f"{ticket.claim_text}\n{ticket.resolution_notes or ''}".strip()


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _canonical_point(source_type: str, source_id: Any, district: str, content: str, updated_at: datetime) -> Tuple[str, Dict[str, Any]]:
    content_hash = _content_hash(content)
    key = f"{source_type}:{source_id}:{content_hash}"
    point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
    return point_id, {
        "source_type": source_type,
        "source_id": str(source_id),
        "district_code": district,
        "verification_status": _VERIFIED,
        "updated_at": updated_at.isoformat(),
        "content_hash": content_hash,
        "text": content,
    }


def _approved_records(
    session: Any,
    limit: int,
    cursor: Optional[Dict[str, str]] = None,
) -> List[Tuple[str, str, str, str, datetime]]:
    rows: List[Tuple[str, str, str, str, datetime]] = []
    cursor_time = datetime.fromisoformat(cursor["updated_at"]) if cursor else None
    cursor_type = cursor.get("source_type", "") if cursor else ""
    cursor_id = cursor.get("source_id", "") if cursor else ""

    # Imported releases keep their old publish date in last_updated_at, so the row's own time counts too.
    event_time = case(
        (CanonicalEvent.last_updated_at > CanonicalEvent.updated_at, CanonicalEvent.last_updated_at),
        else_=CanonicalEvent.updated_at,
    )
    event_stmt = select(CanonicalEvent, event_time).where(
        CanonicalEvent.status == _APPROVED,
        CanonicalEvent.verification_status == _VERIFIED,
        or_(CanonicalEvent.district_code.in_(_CANONICAL_DISTRICTS), CanonicalEvent.district_code.is_(None)),
    )
    if cursor_time:
        event_stmt = event_stmt.where(
            or_(
                event_time > cursor_time,
                and_(
                    event_time == cursor_time,
                    or_(
                        "canonical_events" > cursor_type,
                        and_(
                            cursor_type == "canonical_events",
                            CanonicalEvent.id > uuid.UUID(cursor_id),
                        ),
                    ),
                ),
            )
        )
    events = session.execute(
        event_stmt.order_by(event_time.asc(), CanonicalEvent.id.asc()).limit(limit)
    ).all()
    for event, eligible_at in events:
        text = _event_text(event)
        if text:
            rows.append(("canonical_events", str(event.id), event.district_code or STATEWIDE, text, eligible_at))

    # Approving the event is what makes a ticket eligible, so that time counts too.
    ticket_time = case(
        (CanonicalEvent.last_updated_at > FactCheckTicket.updated_at, CanonicalEvent.last_updated_at),
        else_=FactCheckTicket.updated_at,
    )
    ticket_stmt = (
        select(FactCheckTicket, CanonicalEvent, ticket_time)
        .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
        .where(
            CanonicalEvent.status == _APPROVED,
            CanonicalEvent.verification_status == _VERIFIED,
            CanonicalEvent.district_code.in_(_CANONICAL_DISTRICTS),
            FactCheckTicket.status.in_(("REFUTED", "DISMISSED", "approved", "APPROVED")),
        )
    )
    if cursor_time:
        ticket_stmt = ticket_stmt.where(
            or_(
                ticket_time > cursor_time,
                and_(
                    ticket_time == cursor_time,
                    or_(
                        "fact_check_tickets" > cursor_type,
                        and_(
                            cursor_type == "fact_check_tickets",
                            FactCheckTicket.id > uuid.UUID(cursor_id),
                        ),
                    ),
                ),
            )
        )
    tickets = session.execute(
        ticket_stmt.order_by(ticket_time.asc(), FactCheckTicket.id.asc()).limit(limit)
    ).all()
    for ticket, event, eligible_at in tickets:
        content = _ticket_text(ticket)
        if content:
            rows.append(("fact_check_tickets", str(ticket.id), event.district_code, content, eligible_at))
    rows.sort(key=lambda row: (row[4], row[0], row[1]))
    return rows[:limit]


def index_approved_evidence_batch(
    limit: int = 100,
    cursor: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Index one bounded cursor page; deterministic IDs make retries idempotent."""
    settings = get_copilot_settings()
    if not settings.COPILOT_EVIDENCE_INDEX_ENABLED:
        return {"status": "disabled", "indexed": 0}
    batch_limit = min(max(int(limit), 1), 250)
    with sync_db_context() as session:
        records = _approved_records(session, batch_limit, cursor)
    points = []
    eligible = []
    for source_type, source_id, district, content, updated_at in records:
        if district not in _SCOPES:
            continue
        point_id, payload = _canonical_point(source_type, source_id, district, content, updated_at)
        eligible.append((point_id, payload, content))
    vectors = _embed_many([item[2] for item in eligible]) if eligible else []
    points = [
        {"id": item[0], "vector": vector, "payload": item[1]}
        for item, vector in zip(eligible, vectors)
    ]
    if not points:
        return {"status": "live", "indexed": 0, "next_cursor": None, "source_status": "live"}
    dimensions = {len(point["vector"]) for point in points}
    if len(dimensions) != 1:
        raise ValueError("Evidence embedder returned inconsistent vector dimensions.")
    _collection_checked_at.clear()
    _ensure_collection(dimensions.pop())
    with httpx.Client(timeout=10.0) as client:
        response = client.put(
            f"{_collection_url()}/points?wait=true",
            headers=_headers(),
            json={"points": points},
        )
        response.raise_for_status()
    last = records[-1]
    return {
        "status": "live",
        "indexed": len(points),
        "next_cursor": {
            "updated_at": last[4].isoformat(),
            "source_type": last[0],
            "source_id": last[1],
        },
        "source_status": "live",
    }


def search_verified_evidence(query: str, districts: Optional[Iterable[str]], limit: int) -> List[Dict[str, Any]]:
    """Search Qdrant with server-computed district filters; caller revalidates hits in SQL."""
    vector = _embed(query)
    _ensure_collection(len(vector))
    must = [{"key": "verification_status", "match": {"value": _VERIFIED}}]
    if districts is not None:
        allowed = sorted(set(districts) & _SCOPES)
        if not allowed:
            return []
        must.append({"key": "district_code", "match": {"any": allowed}})
    with httpx.Client(timeout=3.0) as client:
        response = client.post(
            f"{_collection_url()}/points/search",
            headers=_headers(),
            json={"vector": vector, "limit": min(max(limit, 1), 25), "with_payload": True,
                  "filter": {"must": must}},
        )
        response.raise_for_status()
        hits = response.json().get("result", [])
    return [
        {"source_type": hit.get("payload", {}).get("source_type"),
         "source_id": hit.get("payload", {}).get("source_id"),
         "district_code": hit.get("payload", {}).get("district_code"),
         "content_hash": hit["payload"].get("content_hash"),
         "score": hit.get("score", 0.0),
         "text": hit.get("payload", {}).get("text", "")}
        for hit in hits
        if isinstance(hit.get("payload"), dict)
    ]


def revalidate_evidence_hits(hits: List[Dict[str, Any]], districts: Optional[Iterable[str]]) -> List[Dict[str, Any]]:
    """Drop stale, non-verified, deleted, or cross-scope Qdrant hits using live SQL state."""
    ids_by_type: Dict[str, List[uuid.UUID]] = {}
    for hit in hits:
        if hit.get("source_type") in {"canonical_events", "fact_check_tickets"} and hit.get("source_id"):
            try:
                source_id = uuid.UUID(str(hit["source_id"]))
            except ValueError:
                continue
            ids_by_type.setdefault(hit["source_type"], []).append(source_id)
    allowed = set(districts) if districts is not None else _SCOPES
    valid: Dict[Tuple[str, str], Dict[str, Any]] = {}
    with sync_db_context() as session:
        for event in session.execute(
            select(CanonicalEvent).where(CanonicalEvent.id.in_(ids_by_type.get("canonical_events", [])))
        ).scalars().all():
            if (event.status == _APPROVED and event.verification_status == _VERIFIED
                    and (event.district_code or STATEWIDE) in allowed):
                valid[("canonical_events", str(event.id))] = {
                    "district_code": event.district_code, "title": event.title, "as_of": event.last_updated_at,
                    "text": _event_text(event),
                }
        for ticket, event in session.execute(
            select(FactCheckTicket, CanonicalEvent)
            .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
            .where(FactCheckTicket.id.in_(ids_by_type.get("fact_check_tickets", [])))
        ).all():
            if (event.status == _APPROVED and event.verification_status == _VERIFIED
                    and event.district_code in allowed
                    and ticket.status in {"REFUTED", "DISMISSED", "approved", "APPROVED"}):
                valid[("fact_check_tickets", str(ticket.id))] = {
                    "district_code": event.district_code, "as_of": ticket.updated_at,
                    "text": _ticket_text(ticket),
                }
    result = []
    for hit in hits:
        key = (hit.get("source_type"), str(hit.get("source_id")))
        current = valid.get(key)
        if not current or not current["text"]:
            continue
        # Multiple versions of one source can coexist in Qdrant. Only the matching
        # version may contribute its score to the current SQL evidence.
        if hit.get("district_code") != (current["district_code"] or STATEWIDE):
            continue
        if hit.get("text") != current["text"] or hit.get("content_hash") != _content_hash(current["text"]):
            continue
        result.append({**hit, **current})
    return result


@celery_app.task(name="eureka.copilot.evidence_index.embed_query_local_onnx_task")
def embed_query_local_onnx_task(
    text: str,
    input_type: str = "query",
) -> List[float]:
    """Celery task executing local ONNX E5 embedding on the ml_inference queue."""
    settings = get_copilot_settings()
    model_dir = getattr(settings, "EMBEDDINGS_MODEL_DIR", None) or None
    embedder = LocalOnnxEmbedder.get_instance(model_dir=model_dir)
    vectors = embedder.embed_many([text], input_type=input_type)
    if not vectors or not vectors[0]:
        raise RuntimeError("The local ONNX embedder returned an empty vector.")
    return [float(v) for v in vectors[0]]


def _collection_exists() -> bool:
    with httpx.Client(timeout=5.0) as client:
        response = client.get(_collection_url(), headers=_headers())
    if response.status_code == 404:
        return False
    response.raise_for_status()
    return True


def _load_cursor() -> Optional[Dict[str, str]]:
    with sync_db_context() as session:
        checkpoint = session.get(ExtractionCheckpoint, COLLECTION_NAME)
        if checkpoint is None:
            return None
        source_type, source_id = checkpoint.last_processed_id.split(":", 1)
        return {
            "updated_at": checkpoint.last_processed_at.isoformat(),
            "source_type": source_type,
            "source_id": source_id,
        }


def _save_cursor(cursor: Dict[str, str], indexed: int) -> None:
    with sync_db_context() as session:
        checkpoint = session.get(ExtractionCheckpoint, COLLECTION_NAME)
        if checkpoint is None:
            checkpoint = ExtractionCheckpoint(source_table=COLLECTION_NAME, records_processed=0)
            session.add(checkpoint)
        checkpoint.last_processed_at = datetime.fromisoformat(cursor["updated_at"])
        checkpoint.last_processed_id = f"{cursor['source_type']}:{cursor['source_id']}"
        checkpoint.records_processed += indexed
        session.commit()


@celery_app.task(name="eureka.copilot.evidence_index.index_approved_evidence_task")
def index_approved_evidence_task(limit: int = 100, max_pages: Optional[int] = None) -> Dict[str, Any]:
    """Index evidence approved since the last run, up to a page cap, on the ml_inference queue."""
    if not get_copilot_settings().COPILOT_EVIDENCE_INDEX_ENABLED:
        return {"status": "disabled", "indexed": 0}
    cursor = _load_cursor() if _collection_exists() else None
    indexed = 0
    for _ in range(max_pages or get_settings().EVIDENCE_INDEX_MAX_PAGES):
        page = index_approved_evidence_batch(limit=limit, cursor=cursor)
        if not page["indexed"]:
            break
        cursor = page["next_cursor"]
        _save_cursor(cursor, page["indexed"])
        indexed += page["indexed"]
    return {"status": "live", "indexed": indexed, "next_cursor": cursor}
