"""Repository & persistence helpers for the Newspaper subsystem (Phase 2).

Keeps persistence strictly isolated from existing QUAD/IRF ingestion and Neo4j `outbox_events`.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import Text, and_, case, func, literal, or_, select, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.elements import ClauseElement
from sqlalchemy.sql.selectable import Executable

from eureka.core.config import Settings, get_settings
from eureka.newspaper.contracts import resolve_publication_code
from eureka.newspaper.enums import (
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperOutboxStatus,
    NewspaperPageStatus,
)
from eureka.newspaper.models import (
    NewspaperEdition,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPublication,
)
from eureka.newspaper.storage import (
    LocalNewspaperStorage,
    StoredAssetRecord,
    build_original_asset_key,
    build_page_image_key,
    compute_sha256_bytes,
)


class NewspaperPipelineDisabledError(RuntimeError):
    """Raised when mutating Newspaper operations run while NEWSPAPER_PIPELINE_ENABLED=false."""


def require_newspaper_pipeline_enabled(settings: Optional[Settings] = None) -> Settings:
    """Enforce feature-flag guard before invoking Newspaper pipeline persistence."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        raise NewspaperPipelineDisabledError(
            "Newspaper pipeline is disabled (NEWSPAPER_PIPELINE_ENABLED=false)."
        )
    if not cfg.newspaper_is_configured_safely:
        raise RuntimeError("Newspaper pipeline configuration is incomplete or invalid.")
    return cfg


def get_publication_by_code(session: Session, code: str) -> Optional[NewspaperPublication]:
    raw_norm = (code or "").strip().lower()
    if not raw_norm:
        return None
    canon = resolve_publication_code(raw_norm, strict=False)
    stmt = select(NewspaperPublication).where(NewspaperPublication.code == canon)
    row = session.execute(stmt).scalar_one_or_none()
    if row is not None or raw_norm == canon:
        return row
    # Fallback read-only check preserves visibility of legacy pre-alias rows without mutating them.
    return session.execute(
        select(NewspaperPublication).where(NewspaperPublication.code == raw_norm)
    ).scalar_one_or_none()


def list_active_publications(session: Session) -> List[NewspaperPublication]:
    stmt = (
        select(NewspaperPublication)
        .where(NewspaperPublication.is_active.is_(True))
        .order_by(NewspaperPublication.display_name.asc())
    )
    return list(session.execute(stmt).scalars().all())


def get_or_create_publication(
    session: Session,
    *,
    code: str,
    display_name: str,
    language: str = "mr",
    is_active: bool = True,
) -> Tuple[NewspaperPublication, bool]:
    norm_code = (code or "").strip().lower()
    existing = get_publication_by_code(session, norm_code)
    if existing is not None:
        return existing, False

    pub = NewspaperPublication(
        code=norm_code,
        display_name=display_name.strip(),
        language=language.strip().lower(),
        is_active=is_active,
    )
    session.add(pub)
    session.flush()
    return pub, True


def create_edition(
    session: Session,
    *,
    publication_id: uuid.UUID,
    edition_code: str,
    publish_date: date,
    source_type: str,
    original_asset_key: str,
    original_sha256: str,
    expected_page_count: int,
    source_reference: Optional[str] = None,
    status: str = NewspaperEditionStatus.REGISTERED.value,
    metadata_json: Optional[Dict[str, Any]] = None,
) -> NewspaperEdition:
    edition = NewspaperEdition(
        publication_id=publication_id,
        edition_code=edition_code.strip().lower(),
        publish_date=publish_date,
        source_type=source_type.strip(),
        source_reference=source_reference,
        original_asset_key=original_asset_key,
        original_sha256=original_sha256.strip().lower(),
        expected_page_count=expected_page_count,
        status=status,
        metadata_json=metadata_json or {},
    )
    session.add(edition)
    session.flush()
    return edition


def get_edition_with_pages(session: Session, edition_id: uuid.UUID) -> Optional[NewspaperEdition]:
    stmt = (
        select(NewspaperEdition)
        .options(selectinload(NewspaperEdition.pages), selectinload(NewspaperEdition.publication))
        .where(NewspaperEdition.id == edition_id)
    )
    return session.execute(stmt).scalar_one_or_none()


def get_edition_by_logical_key(
    session: Session,
    *,
    publication_id: uuid.UUID,
    edition_code: str,
    publish_date: date,
) -> Optional[NewspaperEdition]:
    stmt = (
        select(NewspaperEdition)
        .options(selectinload(NewspaperEdition.pages))
        .where(
            NewspaperEdition.publication_id == publication_id,
            NewspaperEdition.edition_code == edition_code.strip().lower(),
            NewspaperEdition.publish_date == publish_date,
        )
    )
    return session.execute(stmt).scalar_one_or_none()


def create_page(
    session: Session,
    *,
    edition_id: uuid.UUID,
    page_number: int,
    rendered_image_key: Optional[str] = None,
    rendered_image_sha256: Optional[str] = None,
    ocr_text: Optional[str] = None,
    extraction_method: Optional[str] = None,
    ocr_engine: Optional[str] = None,
    ocr_model_version: Optional[str] = None,
    confidence: Optional[float] = None,
    status: str = NewspaperPageStatus.PENDING.value,
) -> NewspaperPage:
    normalized_text = unicodedata.normalize("NFC", ocr_text) if ocr_text is not None else None
    page = NewspaperPage(
        edition_id=edition_id,
        page_number=page_number,
        rendered_image_key=rendered_image_key,
        rendered_image_sha256=rendered_image_sha256,
        ocr_text=normalized_text,
        extraction_method=extraction_method,
        ocr_engine=ocr_engine,
        ocr_model_version=ocr_model_version,
        confidence=confidence,
        status=status,
    )
    session.add(page)
    session.flush()
    return page


def enqueue_outbox_job(
    session: Session,
    *,
    edition_id: uuid.UUID,
    page_id: uuid.UUID,
    job_type: str = "PAGE_OCR",
    payload: Optional[Dict[str, Any]] = None,
    available_at: Optional[datetime] = None,
) -> NewspaperJobOutbox:
    """Create a pending operational job strictly inside `newspaper_job_outbox`."""
    job = NewspaperJobOutbox(
        edition_id=edition_id,
        page_id=page_id,
        job_type=job_type,
        payload=payload or {},
        status=NewspaperOutboxStatus.PENDING.value,
        attempts=0,
        available_at=available_at or datetime.now(timezone.utc),
    )
    session.add(job)
    session.flush()
    return job


def persist_edition_bundle_with_assets(
    session: Session,
    storage: LocalNewspaperStorage,
    *,
    publication_code: str,
    publication_name: str,
    edition_code: str,
    publish_date: date,
    source_type: str,
    original_payload: bytes,
    original_extension: str = ".pdf",
    page_images: Optional[Sequence[Tuple[int, bytes]]] = None,
    expected_page_count: Optional[int] = None,
    source_reference: Optional[str] = None,
    metadata_json: Optional[Dict[str, Any]] = None,
    process_after: Optional[datetime] = None,
) -> Tuple[NewspaperEdition, List[NewspaperPage], List[NewspaperJobOutbox]]:
    """Persist assets to private storage and atomically register edition, pages, and outbox jobs.

    Cleans up any written storage files automatically if database persistence fails before returning.
    """
    written_keys: List[str] = []
    try:
        orig_sha = compute_sha256_bytes(original_payload)
        orig_key = build_original_asset_key(
            publication_code=publication_code,
            publish_date=publish_date,
            edition_code=edition_code,
            sha256_hex=orig_sha,
            extension=original_extension,
        )
        orig_rec: StoredAssetRecord = storage.store_bytes(
            orig_key,
            original_payload,
            expected_sha256=orig_sha,
            content_type="application/pdf" if original_extension.lower().endswith("pdf") else "application/zip",
        )
        written_keys.append(orig_rec.asset_key)

        page_recs: Dict[int, StoredAssetRecord] = {}
        for page_num, img_bytes in (page_images or []):
            img_key = build_page_image_key(
                publication_code=publication_code,
                publish_date=publish_date,
                edition_code=edition_code,
                page_number=page_num,
                extension=".png",
            )
            img_rec = storage.store_bytes(
                img_key,
                img_bytes,
                content_type="image/png",
            )
            written_keys.append(img_rec.asset_key)
            page_recs[page_num] = img_rec

        total_pages = expected_page_count or len(page_recs) or 1
        pub, _ = get_or_create_publication(
            session,
            code=publication_code,
            display_name=publication_name,
        )
        edition = create_edition(
            session,
            publication_id=pub.id,
            edition_code=edition_code,
            publish_date=publish_date,
            source_type=source_type,
            source_reference=source_reference,
            original_asset_key=orig_rec.asset_key,
            original_sha256=orig_rec.sha256,
            expected_page_count=total_pages,
            status=NewspaperEditionStatus.QUEUED.value,
            metadata_json=metadata_json or {},
        )

        pages: List[NewspaperPage] = []
        jobs: List[NewspaperJobOutbox] = []
        for page_num in range(1, total_pages + 1):
            img_rec_opt = page_recs.get(page_num)
            page = create_page(
                session,
                edition_id=edition.id,
                page_number=page_num,
                rendered_image_key=img_rec_opt.asset_key if img_rec_opt else None,
                rendered_image_sha256=img_rec_opt.sha256 if img_rec_opt else None,
                status=NewspaperPageStatus.PENDING.value,
            )
            pages.append(page)
            job = enqueue_outbox_job(
                session,
                edition_id=edition.id,
                page_id=page.id,
                job_type="PAGE_OCR",
                available_at=process_after,
                payload={
                    "edition_id": str(edition.id),
                    "page_id": str(page.id),
                    "page_number": page.page_number,
                },
            )
            jobs.append(job)

        session.flush()
        return edition, pages, jobs
    except Exception:
        storage.cleanup_orphans(written_keys)
        raise


MOCK_OCR_ENGINE_NAME = "deterministic_mock_ocr"
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 200
DEFAULT_FUZZY_THRESHOLD = 0.35
MIN_TRIGRAM_QUERY_CHARS = 3
DEFAULT_SNIPPET_MAX_LEN = 240
_LIKE_META_CHARS = ("\\", "%", "_")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class NewspaperSearchHit:
    """Provenance-complete search result for a completed newspaper page."""

    publication_code: str
    publication_name: str
    edition_id: uuid.UUID
    edition_code: str
    publish_date: date
    page_id: uuid.UUID
    page_number: int
    extraction_method: Optional[str]
    ocr_engine: Optional[str]
    ocr_model_version: Optional[str]
    is_mock: bool
    confidence: Optional[float]
    snippet: str
    match_mode: str
    similarity_score: float
    rendered_image_key: Optional[str]


class _ExplainSelect(Executable, ClauseElement):
    """SQLAlchemy Executable wrapper compiling PostgreSQL EXPLAIN on parameterized Select statements."""

    inherit_cache = False

    def __init__(self, stmt: Any, *, analyze: bool = False) -> None:
        self.stmt = stmt
        self.analyze = analyze


@compiles(_ExplainSelect, "postgresql")
def _compile_explain_postgresql(element: _ExplainSelect, compiler: Any, **kw: Any) -> str:
    prefix = "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " if element.analyze else "EXPLAIN "
    return prefix + compiler.process(element.stmt, **kw)


def normalize_newspaper_query(query: Optional[str]) -> str:
    """Normalize a newspaper search query consistently to trimmed Unicode NFC."""
    return unicodedata.normalize("NFC", query or "").strip()


def escape_like_literal(value: str, escape_char: str = "\\") -> str:
    """Escape SQL LIKE/ILIKE wildcard characters (\\, %, _) so user literals never act as wildcards."""
    return (
        value.replace(escape_char, escape_char + escape_char)
        .replace("%", escape_char + "%")
        .replace("_", escape_char + "_")
    )


def is_mock_page_extraction(
    extraction_method: Optional[str],
    ocr_engine: Optional[str],
) -> bool:
    """Identify test/mock extraction provenance unambiguously."""
    method_norm = (extraction_method or "").strip().upper()
    engine_norm = (ocr_engine or "").strip().lower()
    return method_norm == NewspaperExtractionMethod.MOCK.value or engine_norm == MOCK_OCR_ENGINE_NAME


def _get_session_dialect_name(session: Session) -> str:
    try:
        bind = session.get_bind()
    except Exception:
        return ""
    dialect = getattr(bind, "dialect", None)
    return str(getattr(dialect, "name", "") or "").lower()


def _query_unicode_variants(query: Optional[str]) -> Tuple[str, Tuple[str, ...]]:
    raw_trimmed = (query or "").strip()
    if not raw_trimmed:
        return "", ()
    q_nfc = unicodedata.normalize("NFC", raw_trimmed).strip()
    q_nfd = unicodedata.normalize("NFD", q_nfc).strip()
    variants = tuple(dict.fromkeys(v for v in (q_nfc, q_nfd, raw_trimmed) if v))
    return q_nfc, variants


def _has_like_metachars(value: str) -> bool:
    return any(ch in value for ch in _LIKE_META_CHARS)


def _count_trigram_eligible_chars(value: str) -> int:
    """Count letters, numerals, and combining marks (ignoring whitespace/punctuation)."""
    return sum(1 for ch in value if unicodedata.category(ch)[:1] in ("L", "N", "M"))


def _is_fuzzy_eligible(q_nfc: str, *, fuzzy: bool, dialect_name: str) -> bool:
    if not fuzzy or dialect_name != "postgresql":
        return False
    # Wildcard/escape queries are always treated as literal exact lookups so '%' / '_' never widen results.
    if _has_like_metachars(q_nfc):
        return False
    if len(q_nfc) < MIN_TRIGRAM_QUERY_CHARS:
        return False
    return _count_trigram_eligible_chars(q_nfc) >= MIN_TRIGRAM_QUERY_CHARS


def _non_mock_filter_clause() -> Any:
    return and_(
        func.upper(func.coalesce(NewspaperPage.extraction_method, "")) != NewspaperExtractionMethod.MOCK.value,
        func.lower(func.coalesce(NewspaperPage.ocr_engine, "")) != MOCK_OCR_ENGINE_NAME,
    )


def _exact_text_match_clause(variants: Sequence[str]) -> Any:
    clauses = [
        NewspaperPage.ocr_text.ilike(f"%{escape_like_literal(variant)}%", escape="\\")
        for variant in variants
    ]
    return clauses[0] if len(clauses) == 1 else or_(*clauses)


def _apply_common_search_filters(
    stmt: Any,
    *,
    publication_code: Optional[str] = None,
    edition_code: Optional[str] = None,
    edition_id: Optional[uuid.UUID] = None,
    publish_date: Optional[date] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page_number: Optional[int] = None,
    include_mock: bool = False,
    allowed_edition_ids: Optional[Sequence[uuid.UUID]] = None,
) -> Any:
    stmt = stmt.where(
        NewspaperPage.status == NewspaperPageStatus.COMPLETED.value,
        NewspaperPage.ocr_text.is_not(None),
    )
    if not include_mock:
        stmt = stmt.where(_non_mock_filter_clause())
    if allowed_edition_ids is not None:
        stmt = stmt.where(NewspaperEdition.id.in_(tuple(allowed_edition_ids)))
    if edition_id is not None:
        stmt = stmt.where(NewspaperEdition.id == edition_id)
    if publication_code and publication_code.strip():
        canon_pub = resolve_publication_code(publication_code, strict=False)
        stmt = stmt.where(NewspaperPublication.code == canon_pub)
    if edition_code and edition_code.strip():
        stmt = stmt.where(NewspaperEdition.edition_code == edition_code.strip().lower())
    if publish_date is not None:
        stmt = stmt.where(NewspaperEdition.publish_date == publish_date)
    if date_from is not None:
        stmt = stmt.where(NewspaperEdition.publish_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(NewspaperEdition.publish_date <= date_to)
    if page_number is not None:
        stmt = stmt.where(NewspaperPage.page_number == int(page_number))
    return stmt


def _char_trigrams(text_val: str) -> Set[str]:
    cleaned = _WS_RE.sub(" ", text_val.strip().lower())
    if len(cleaned) < 3:
        return {cleaned} if cleaned else set()
    padded = f" {cleaned} "
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def _find_best_fuzzy_offset(clean_text: str, query_nfc: str) -> int:
    """Locate the token offset in NFC text with highest trigram overlap for fuzzy snippet centering."""
    q_trigrams = _char_trigrams(query_nfc)
    if not q_trigrams:
        return 0
    best_idx = 0
    best_score = 0.0
    for match in re.finditer(r"\S+", clean_text):
        tok_trigrams = _char_trigrams(match.group(0))
        if not tok_trigrams:
            continue
        inter = len(q_trigrams & tok_trigrams)
        if inter == 0:
            continue
        score = inter / len(q_trigrams | tok_trigrams)
        if score > best_score:
            best_score = score
            best_idx = match.start()
    return best_idx


def _extract_marathi_snippet(
    ocr_text: Optional[str],
    query_nfc: str,
    *,
    match_mode: str = "exact",
    max_len: int = DEFAULT_SNIPPET_MAX_LEN,
) -> str:
    """Extract a Devanagari-safe NFC snippet centered on the matched term or fuzzy extent."""
    normalized = unicodedata.normalize("NFC", ocr_text or "")
    clean = _WS_RE.sub(" ", normalized).strip()
    if not clean:
        return ""
    if max_len < 1:
        return ""
    if len(clean) <= max_len:
        return clean

    lower_clean = clean.lower()
    idx = lower_clean.find(query_nfc.lower())
    if idx == -1:
        tokens = sorted((t for t in query_nfc.split() if len(t) >= 2), key=len, reverse=True)
        for tok in tokens:
            tok_idx = lower_clean.find(tok.lower())
            if tok_idx != -1:
                idx = tok_idx
                break
    if idx == -1 and match_mode == "trigram_fuzzy":
        idx = _find_best_fuzzy_offset(clean, query_nfc)
    if idx == -1:
        idx = 0

    start = max(0, idx - max_len // 3)
    end = min(len(clean), start + max_len)
    if end == len(clean):
        start = max(0, end - max_len)

    if start > 0:
        space_pos = clean.find(" ", start)
        if space_pos != -1 and space_pos - start <= 20 and space_pos + 1 < end:
            start = space_pos + 1
        while start < end and unicodedata.category(clean[start])[:1] == "M":
            start += 1

    if end < len(clean):
        rspace = clean.rfind(" ", start, end)
        if rspace != -1 and end - rspace <= 20 and rspace > start:
            end = rspace
        while end < len(clean) and unicodedata.category(clean[end])[:1] == "M":
            end += 1

    snippet = clean[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(clean):
        snippet = snippet + "..."
    return snippet


def _validate_and_bound_search_args(
    *,
    query: str,
    date_from: Optional[date],
    date_to: Optional[date],
    page_number: Optional[int],
    similarity_threshold: float,
    limit: int,
    offset: int,
) -> Optional[Tuple[str, Tuple[str, ...], float, int, int]]:
    threshold = float(similarity_threshold)
    if not (0.0 < threshold <= 1.0):
        raise ValueError(f"similarity_threshold must be in (0.0, 1.0], got {similarity_threshold!r}.")

    q_nfc, variants = _query_unicode_variants(query)
    if not variants or limit <= 0:
        return None
    if date_from is not None and date_to is not None and date_from > date_to:
        return None
    if page_number is not None and int(page_number) < 1:
        return None

    bounded_limit = min(int(limit), MAX_SEARCH_LIMIT)
    bounded_offset = max(0, int(offset))
    return q_nfc, variants, threshold, bounded_limit, bounded_offset


def build_newspaper_search_statement(
    *,
    dialect_name: str,
    query: str,
    publication_code: Optional[str] = None,
    edition_code: Optional[str] = None,
    edition_id: Optional[uuid.UUID] = None,
    publish_date: Optional[date] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page_number: Optional[int] = None,
    fuzzy: bool = True,
    similarity_threshold: float = DEFAULT_FUZZY_THRESHOLD,
    include_mock: bool = False,
    allowed_edition_ids: Optional[Sequence[uuid.UUID]] = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
    offset: int = 0,
) -> Optional[Tuple[Any, str, bool, float]]:
    """Build the SQLAlchemy Select statement for provenance-aware Newspaper search."""
    validated = _validate_and_bound_search_args(
        query=query,
        date_from=date_from,
        date_to=date_to,
        page_number=page_number,
        similarity_threshold=similarity_threshold,
        limit=limit,
        offset=offset,
    )
    if validated is None:
        return None
    q_nfc, variants, threshold, bounded_limit, bounded_offset = validated

    exact_cond = _exact_text_match_clause(variants)
    use_fuzzy = _is_fuzzy_eligible(q_nfc, fuzzy=fuzzy, dialect_name=dialect_name)

    if use_fuzzy:
        fuzzy_clauses = [
            NewspaperPage.ocr_text.op("%>", is_comparison=True)(literal(variant, type_=Text()))
            for variant in variants
        ]
        fuzzy_cond = fuzzy_clauses[0] if len(fuzzy_clauses) == 1 else or_(*fuzzy_clauses)
        text_cond = or_(exact_cond, fuzzy_cond)

        if len(variants) == 1:
            fuzzy_sim_expr = func.word_similarity(literal(variants[0], type_=Text()), NewspaperPage.ocr_text)
        else:
            fuzzy_sim_expr = func.greatest(
                *(func.word_similarity(literal(v, type_=Text()), NewspaperPage.ocr_text) for v in variants)
            )
        is_exact_expr = case((exact_cond, literal(1)), else_=literal(0)).label("is_exact")
        sim_expr = case((exact_cond, literal(1.0)), else_=fuzzy_sim_expr).label("similarity_score")
        order_clauses = (
            is_exact_expr.desc(),
            sim_expr.desc(),
            NewspaperEdition.publish_date.desc(),
            NewspaperPage.page_number.asc(),
            NewspaperPage.id.asc(),
        )
    else:
        text_cond = exact_cond
        is_exact_expr = literal(1).label("is_exact")
        sim_expr = literal(1.0).label("similarity_score")
        order_clauses = (
            NewspaperEdition.publish_date.desc(),
            NewspaperPage.page_number.asc(),
            NewspaperPage.id.asc(),
        )

    stmt = (
        select(
            NewspaperPage,
            NewspaperEdition,
            NewspaperPublication,
            is_exact_expr,
            sim_expr,
        )
        .join(NewspaperEdition, NewspaperPage.edition_id == NewspaperEdition.id)
        .join(NewspaperPublication, NewspaperEdition.publication_id == NewspaperPublication.id)
        .where(text_cond)
    )
    stmt = _apply_common_search_filters(
        stmt,
        publication_code=publication_code,
        edition_code=edition_code,
        edition_id=edition_id,
        publish_date=publish_date,
        date_from=date_from,
        date_to=date_to,
        page_number=page_number,
        include_mock=include_mock,
        allowed_edition_ids=allowed_edition_ids,
    )
    stmt = stmt.order_by(*order_clauses).limit(bounded_limit).offset(bounded_offset)
    return stmt, q_nfc, use_fuzzy, threshold


def _set_local_pg_trgm_threshold(session: Session, threshold: float) -> None:
    session.execute(
        text("SELECT set_config('pg_trgm.word_similarity_threshold', :thresh, true)"),
        {"thresh": f"{threshold:.4f}"},
    )


def _row_to_search_hit(
    page: NewspaperPage,
    edition: NewspaperEdition,
    publication: NewspaperPublication,
    *,
    match_mode: str,
    raw_sim: Any,
    q_nfc: str,
    snippet_max_len: int,
) -> NewspaperSearchHit:
    score = 1.0 if match_mode == "exact" else round(max(0.0, min(1.0, float(raw_sim or 0.0))), 4)
    return NewspaperSearchHit(
        publication_code=publication.code,
        publication_name=publication.display_name,
        edition_id=edition.id,
        edition_code=edition.edition_code,
        publish_date=edition.publish_date,
        page_id=page.id,
        page_number=page.page_number,
        extraction_method=page.extraction_method,
        ocr_engine=page.ocr_engine,
        ocr_model_version=page.ocr_model_version,
        is_mock=is_mock_page_extraction(page.extraction_method, page.ocr_engine),
        confidence=page.confidence,
        snippet=_extract_marathi_snippet(
            page.ocr_text,
            q_nfc,
            match_mode=match_mode,
            max_len=snippet_max_len,
        ),
        match_mode=match_mode,
        similarity_score=score,
        rendered_image_key=page.rendered_image_key,
    )


def _set_local_statement_timeout(session: Session, timeout_ms: int) -> None:
    bounded_ms = max(100, min(int(timeout_ms), 60_000))
    session.execute(
        text("SELECT set_config('statement_timeout', :val, true)"),
        {"val": f"{bounded_ms}ms"},
    )


def search_newspaper_pages(
    session: Session,
    *,
    query: str,
    publication_code: Optional[str] = None,
    edition_code: Optional[str] = None,
    edition_id: Optional[uuid.UUID] = None,
    publish_date: Optional[date] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page_number: Optional[int] = None,
    fuzzy: bool = True,
    similarity_threshold: float = DEFAULT_FUZZY_THRESHOLD,
    include_mock: bool = False,
    allowed_edition_ids: Optional[Sequence[uuid.UUID]] = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
    offset: int = 0,
    snippet_max_len: int = DEFAULT_SNIPPET_MAX_LEN,
    statement_timeout_ms: Optional[int] = None,
) -> List[NewspaperSearchHit]:
    """Search completed newspaper OCR text with NFC normalization, wildcard safety, pg_trgm fuzzy matching, and provenance.

    Uses exact-first two-stage execution on PostgreSQL when fuzzy matching is enabled so common
    exact queries return without evaluating expensive `word_similarity()` across every matching row.
    """
    if allowed_edition_ids is not None and len(allowed_edition_ids) == 0:
        return []
    dialect_name = _get_session_dialect_name(session)
    if dialect_name == "postgresql" and statement_timeout_ms is not None:
        _set_local_statement_timeout(session, statement_timeout_ms)
    validated = _validate_and_bound_search_args(
        query=query,
        date_from=date_from,
        date_to=date_to,
        page_number=page_number,
        similarity_threshold=similarity_threshold,
        limit=limit,
        offset=offset,
    )
    if validated is None:
        return []

    q_nfc, variants, threshold, bounded_limit, bounded_offset = validated
    use_fuzzy = _is_fuzzy_eligible(q_nfc, fuzzy=fuzzy, dialect_name=dialect_name)

    if not use_fuzzy:
        built = build_newspaper_search_statement(
            dialect_name=dialect_name,
            query=query,
            publication_code=publication_code,
            edition_code=edition_code,
            edition_id=edition_id,
            publish_date=publish_date,
            date_from=date_from,
            date_to=date_to,
            page_number=page_number,
            fuzzy=False,
            similarity_threshold=similarity_threshold,
            include_mock=include_mock,
            allowed_edition_ids=allowed_edition_ids,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        if built is None:
            return []
        stmt, _, _, _ = built
        rows = session.execute(stmt).all()
        return [
            _row_to_search_hit(
                page, edition, publication,
                match_mode="exact", raw_sim=1.0, q_nfc=q_nfc, snippet_max_len=snippet_max_len,
            )
            for page, edition, publication, _is_ex, _sim in rows
        ]

    # Stage 1: Exact substring match first (avoids running `%>` + `word_similarity` when exact fills page).
    exact_cond = _exact_text_match_clause(variants)
    exact_stmt = (
        select(NewspaperPage, NewspaperEdition, NewspaperPublication)
        .join(NewspaperEdition, NewspaperPage.edition_id == NewspaperEdition.id)
        .join(NewspaperPublication, NewspaperEdition.publication_id == NewspaperPublication.id)
        .where(exact_cond)
    )
    exact_stmt = _apply_common_search_filters(
        exact_stmt,
        publication_code=publication_code,
        edition_code=edition_code,
        edition_id=edition_id,
        publish_date=publish_date,
        date_from=date_from,
        date_to=date_to,
        page_number=page_number,
        include_mock=include_mock,
        allowed_edition_ids=allowed_edition_ids,
    )
    exact_stmt = exact_stmt.order_by(
        NewspaperEdition.publish_date.desc(),
        NewspaperPage.page_number.asc(),
        NewspaperPage.id.asc(),
    ).limit(bounded_limit).offset(bounded_offset)

    exact_rows = session.execute(exact_stmt).all()
    hits: List[NewspaperSearchHit] = [
        _row_to_search_hit(
            page, edition, publication,
            match_mode="exact", raw_sim=1.0, q_nfc=q_nfc, snippet_max_len=snippet_max_len,
        )
        for page, edition, publication in exact_rows
    ]
    if len(hits) >= bounded_limit:
        return hits

    # Stage 2: Fuzzy fallback strictly on non-exact rows for the remaining slots.
    remaining = bounded_limit - len(hits)
    if bounded_offset == 0 or len(hits) > 0:
        fuzzy_offset = 0
    else:
        exact_count_stmt = (
            select(func.count(NewspaperPage.id))
            .join(NewspaperEdition, NewspaperPage.edition_id == NewspaperEdition.id)
            .join(NewspaperPublication, NewspaperEdition.publication_id == NewspaperPublication.id)
            .where(exact_cond)
        )
        exact_count_stmt = _apply_common_search_filters(
            exact_count_stmt,
            publication_code=publication_code,
            edition_code=edition_code,
            edition_id=edition_id,
            publish_date=publish_date,
            date_from=date_from,
            date_to=date_to,
            page_number=page_number,
            include_mock=include_mock,
            allowed_edition_ids=allowed_edition_ids,
        )
        exact_total = int(session.execute(exact_count_stmt).scalar_one())
        fuzzy_offset = max(0, bounded_offset - exact_total)

    _set_local_pg_trgm_threshold(session, threshold)
    fuzzy_clauses = [
        NewspaperPage.ocr_text.op("%>", is_comparison=True)(literal(variant, type_=Text()))
        for variant in variants
    ]
    fuzzy_cond = fuzzy_clauses[0] if len(fuzzy_clauses) == 1 else or_(*fuzzy_clauses)
    if len(variants) == 1:
        fuzzy_sim_expr = func.word_similarity(literal(variants[0], type_=Text()), NewspaperPage.ocr_text)
    else:
        fuzzy_sim_expr = func.greatest(
            *(func.word_similarity(literal(v, type_=Text()), NewspaperPage.ocr_text) for v in variants)
        )
    fuzzy_stmt = (
        select(
            NewspaperPage,
            NewspaperEdition,
            NewspaperPublication,
            fuzzy_sim_expr.label("similarity_score"),
        )
        .join(NewspaperEdition, NewspaperPage.edition_id == NewspaperEdition.id)
        .join(NewspaperPublication, NewspaperEdition.publication_id == NewspaperPublication.id)
        .where(and_(fuzzy_cond, ~exact_cond))
    )
    fuzzy_stmt = _apply_common_search_filters(
        fuzzy_stmt,
        publication_code=publication_code,
        edition_code=edition_code,
        edition_id=edition_id,
        publish_date=publish_date,
        date_from=date_from,
        date_to=date_to,
        page_number=page_number,
        include_mock=include_mock,
        allowed_edition_ids=allowed_edition_ids,
    )
    fuzzy_stmt = fuzzy_stmt.order_by(
        fuzzy_sim_expr.desc(),
        NewspaperEdition.publish_date.desc(),
        NewspaperPage.page_number.asc(),
        NewspaperPage.id.asc(),
    ).limit(remaining).offset(fuzzy_offset)

    fuzzy_rows = session.execute(fuzzy_stmt).all()
    for page, edition, publication, raw_sim in fuzzy_rows:
        hits.append(
            _row_to_search_hit(
                page, edition, publication,
                match_mode="trigram_fuzzy", raw_sim=raw_sim, q_nfc=q_nfc, snippet_max_len=snippet_max_len,
            )
        )
    return hits


def explain_newspaper_search_plan(
    session: Session,
    *,
    query: str,
    publication_code: Optional[str] = None,
    edition_code: Optional[str] = None,
    publish_date: Optional[date] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page_number: Optional[int] = None,
    fuzzy: bool = True,
    similarity_threshold: float = DEFAULT_FUZZY_THRESHOLD,
    include_mock: bool = False,
    limit: int = DEFAULT_SEARCH_LIMIT,
    offset: int = 0,
    disable_seqscan: bool = False,
    analyze: bool = False,
) -> List[str]:
    """Return PostgreSQL EXPLAIN plan lines for `search_newspaper_pages` without leaking session GUC state."""
    dialect_name = _get_session_dialect_name(session)
    if dialect_name != "postgresql":
        raise RuntimeError(f"explain_newspaper_search_plan requires PostgreSQL, got dialect={dialect_name!r}.")

    built = build_newspaper_search_statement(
        dialect_name=dialect_name,
        query=query,
        publication_code=publication_code,
        edition_code=edition_code,
        publish_date=publish_date,
        date_from=date_from,
        date_to=date_to,
        page_number=page_number,
        fuzzy=fuzzy,
        similarity_threshold=similarity_threshold,
        include_mock=include_mock,
        limit=limit,
        offset=offset,
    )
    if built is None:
        return []

    stmt, _, use_fuzzy, threshold = built
    if use_fuzzy:
        _set_local_pg_trgm_threshold(session, threshold)

    prev_seqscan: Optional[str] = None
    if disable_seqscan:
        prev_seqscan = str(session.execute(text("SHOW enable_seqscan")).scalar_one())
        session.execute(text("SET LOCAL enable_seqscan = off"))
    try:
        rows = session.execute(_ExplainSelect(stmt, analyze=analyze)).scalars().all()
        result = [str(line) for line in rows]
    except Exception:
        raise
    else:
        if disable_seqscan and prev_seqscan is not None:
            restore_val = "on" if prev_seqscan.lower() in ("on", "true", "1") else "off"
            session.execute(text(f"SET LOCAL enable_seqscan = {restore_val}"))
        return result


def search_pages_trigram(
    session: Session,
    *,
    query: str,
    publication_code: Optional[str] = None,
    limit: int = 20,
    include_mock: bool = False,
) -> List[NewspaperPage]:
    """Query completed OCR text cleanly (backed by PostgreSQL pg_trgm GIN index)."""
    _, variants = _query_unicode_variants(query)
    if not variants or limit <= 0:
        return []

    bounded_limit = min(int(limit), MAX_SEARCH_LIMIT)
    stmt = (
        select(NewspaperPage)
        .join(NewspaperEdition, NewspaperPage.edition_id == NewspaperEdition.id)
        .join(NewspaperPublication, NewspaperEdition.publication_id == NewspaperPublication.id)
        .where(_exact_text_match_clause(variants))
    )
    stmt = _apply_common_search_filters(
        stmt,
        publication_code=publication_code,
        include_mock=include_mock,
    )
    stmt = stmt.order_by(NewspaperEdition.publish_date.desc(), NewspaperPage.page_number.asc()).limit(bounded_limit)
    return list(session.execute(stmt).scalars().all())
