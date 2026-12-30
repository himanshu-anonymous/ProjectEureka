# Project EUREKA — Phase 3: Engine-Neutral Newspaper Acquisition (`phase3-acquisition.md`)

**Branch:** `feature/newspaper-ingestion-ocr` (at `0d576ab`, zero commits/pushes)\
**Subsystem Location:** [backend/src/eureka/newspaper/](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper)\
**Phase Status:** **COMPLETE** *(Engine-neutral acquisition contracts, security-hardened PDF/ZIP validators, `DirectUploadAdapter`, idempotent `NewspaperAcquisitionService`, orphan cleanup, and all four verification levels — L1 unit/security, L2 PG16 `5433` + storage integration, L3 E2E PDF & ZIP acquisition workflows, and L4 regression/isolation/licensing checks — passed cleanly with `305 passed, 1 skipped, 0 failed` across the full 28-file backend test suite. Phase 1 real-world OCR accuracy benchmark remains independently **COMPLETE PARTIAL INVESTIGATION — BLOCKED FOR FINAL ACCURACY EVALUATION**, and HTTP upload routes remain unexposed pending Phase 0 auth/CORS review.)*\
**Date:** 2026-12-13

---

## 1. Phase Boundary & Phase 1 Dependency Status

- **Phase 1 Finalization:**
  - Isolated `PaddleOCR lang="hi"` small-crop verification (`pad_lang_hi_small_verify` on `p02_r1_hi_verify_small.png`, `747x480`, `200 DPI`) confirmed both empirically and via `paddleocr/_pipelines/ocr.py` (`DEVANAGARI_LANGS`) that `"hi"` and `"mr"` share `devanagari_PP-OCRv5_mobile_rec` (`wall_runtime_ms=29292.69`, `line_count=45`, `mean_confidence=0.9586`, `peak_tracemalloc_mb=14.51`).
  - Phase 1 status is formally recorded as **`COMPLETE PARTIAL INVESTIGATION — BLOCKED FOR FINAL ACCURACY EVALUATION`** in [phase1-ocr-benchmark.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/docs/features/newspaper/phase1-ocr-benchmark.md) and [decision.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/docs/features/newspaper/decision.md). Real-world CER/WER calculation, verified ground-truth references, authentic Marathi broadsheet coverage, and final OCR engine selection remain open/blocked.
- **Phase 3 Scope Implemented (Strictly Engine-Neutral & Unexposed):**
  - `EditionBundle` and `PageInventoryItem` contracts ([contracts.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/contracts.py))
  - Pure-Python PDF structural validator, filename sanitizer, and ZIP security validator ([validators.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/validators.py))
  - `BaseNewspaperAdapter` & `DirectUploadAdapter` ([adapters.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/adapters.py))
  - `NewspaperAcquisitionService`, `DuplicateEditionConflictError`, & `AcquisitionOutcome` ([services.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/services.py))
- **Out of Scope / Untouched in Phase 3:** FastAPI newspaper upload/read routes, Celery `newspaper_ocr` queue/worker, Beat schedules, OCR engines, PyMuPDF/AGPL production dependency additions, `backend/uv.lock`, `quad_ingestion`, `irf_binding`, `outbox_events`, `auth.py`, migrations `001`–`007`, and `frontend/MCC`.

---

## 2. Implemented Acquisition Components

| Module | Public API | Responsibilities |
|---|---|---|
| [contracts.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/contracts.py) | `PageInventoryItem`, `EditionBundle`, `ContractValidationError` | Immutable source-neutral acquisition bundle enforcing canonical normalized codes, valid SHA-256 hex digest, non-empty payload, and `1..N` inventory consistency. |
| [validators.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/validators.py) | `sanitize_upload_filename`, `inspect_and_validate_pdf_bytes`, `validate_zip_package`, `ValidatedPDFSummary`, `ValidatedZIPSummary`, `PackageValidationError`, `PDFPageCounter` | Filename sanitization, PDF integrity/encryption/page counting, and streaming ZIP decompression/traversal/symlink/encryption/mixed-content defenses. |
| [adapters.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/adapters.py) | `BaseNewspaperAdapter`, `DirectUploadAdapter` | Separate inheritance root from `BaseIngestionAdapter` (QUAD); validates uploads, optional caller SHA-256 checksum, natural page ordering, and emits `EditionBundle`. |
| [services.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/services.py) | `NewspaperAcquisitionService`, `AcquisitionOutcome`, `DuplicateEditionConflictError` | Enforces `NEWSPAPER_PIPELINE_ENABLED`, performs idempotent deduplication (`deduplicated=True`, `0` new jobs) vs conflicting SHA-256 rejection, persists assets + metadata + `newspaper_job_outbox` atomically with rollback orphan cleanup. |
| [\_\_init\_\_.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/__init__.py) | Package exports | Re-exports Phase 2 and Phase 3 domain contracts cleanly without importing any OCR or native PDF binary library. |

---

## 3. Security Controls & ZIP/PDF Hardening

1. **Filename Sanitization (`sanitize_upload_filename`):** Rejects blank strings, `/`, `\`, `:`, `\x00`, `.` / `..` segments, and extensions outside `.pdf`/`.zip`.
2. **PDF Validation (`inspect_and_validate_pdf_bytes`):**
   - Rejects empty payloads and sizes exceeding `max_bytes` (default `100 MiB`).
   - Verifies `%PDF-1.x` / `%PDF-2.x` signature in the first `1024` bytes and `%%EOF` marker in the trailing `4096` bytes.
   - Rejects password-protected / encrypted PDFs (`/Encrypt`).
   - Extracts page count in pure Python (`1..128` default), verified against the real 14-page `Lokmat Samachar` PDF (`ValidatedPDFSummary(page_count=14, pdf_version='1.3', size_bytes=17954608, sha256='ca9350...270')`), while exposing `custom_page_counter: Optional[PDFPageCounter]` for Phase 4 once PDF native dependencies are approved.
3. **ZIP Archive Hardening (`validate_zip_package`):**
   - Rejects corrupt archives (`BadZipFile`, `zlib.error`, `EOFError`, `RuntimeError` — including forged header/CRC mismatches).
   - Rejects path traversal (`..`), absolute paths (`/`), drive colons (`:`), null bytes, backslashes (`\`), POSIX symbolic links (`S_ISLNK`), encrypted entries (`flag_bits & 0x1`), empty entries, >`256` entries, disallowed extensions (allowed: `.pdf`, `.png`, `.jpg`, `.jpeg`, `.tiff`), and mixed PDF + image archives.
   - Enforces compression ratio (`<= 25.0x`) and `256 MiB` uncompressed budget both on directory headers AND dynamically during `64 KiB` chunked decompression to defeat forged-header zip bombs.
   - Applies deterministic natural page sorting (`page_1.png`, `page_2.png`, ..., `page_10.png`).
4. **Database & Storage Transaction Safety (`NewspaperAcquisitionService`):**
   - Enforces `NEWSPAPER_PIPELINE_ENABLED=true` fail-closed.
   - Checks logical uniqueness `(publication_id, edition_code, publish_date)`: identical SHA-256 returns `deduplicated=True` (`0` duplicate rows/jobs/files); differing SHA-256 raises `DuplicateEditionConflictError` before touching disk.
   - Delegates new editions to `persist_edition_bundle_with_assets()`, ensuring rollback triggers `storage.cleanup_orphans()` so zero orphaned files remain if PostgreSQL flush fails.

---

## 4. PDF Processing Licensing Audit (Phase 3 Gate Verification)

Verified directly against installed package metadata and license notices (`venv311`) with `backend/requirements.txt` and `backend/uv.lock` left untouched:

| Package | Inspected License | Production Gate Verdict |
|---|---|---|
| `pymupdf==2.2` | `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License` | **Blocked from production API/worker requirements** unless formal legal review approves AGPL compliance or procures an Artifex Commercial License. |
| `pypdfium2==5.15.2` | `BSD-3-Clause, Apache-2.0` (`LICENSES/` inspected: `pdfium.txt`, `freetype.txt`, `harfbuzz.txt`, `icu.txt`, `libjpeg_turbo`, `libpng.txt`, `libtiff.txt`, `libopenjpeg.txt`, `zlib.txt`, `abseil.txt`, `lcms.txt`, `CC-BY-4.0.txt` — zero GPL/AGPL) | **Recommended permissive candidate** for Phase 4 PDF rendering/page-counting (`PDFPageCounter` seam ready) subject to legal sign-off. |
| `paddleocr==3.4.1`, `paddlepaddle==3.3.1`, `pytesseract==0.3.13` | `Apache-2.0` | Permissive license; model selection still **BLOCKED** pending Phase 1 authentic Marathi L3 benchmark. |

---

## 5. Four-Level Test Results

All disposable PostgreSQL 16 tests ran exclusively against `eureka_postgres` (`postgres:16-alpine`) on port `5433` (`eureka_migration_disposable`), never touching Windows PostgreSQL port `5432`. Note: host environment sets `HTTP_PROXY=http://127.0.0.1:57600` with empty `NO_PROXY`, which intercepts loopback Hermes fallback probes unless `NO_PROXY=127.0.0.1,localhost` is set.

| Check ID | Level | Command / Scope | Result | Evidence |
|---|---|---|---|---|
| `P3-L1-01` | Level 1 | `test_l1_contracts_and_invariants`, `test_l1_filename_sanitization_blocks_traversal_and_unsafe_exts`, `test_l1_pdf_validation_rejects_malformed_truncated_encrypted_oversized` | **PASS** | Contract validation, unsafe filenames, empty/headerless/truncated/`/Encrypt`/oversized PDF rejection verified. |
| `P3-L1-02` | Level 1 | `test_l1_zip_security_defends_traversal_symlink_encrypted_extensions_and_bombs`, `test_l1_direct_upload_adapter_validates_sha256_and_custom_counter`, `test_l1_service_blocks_when_pipeline_feature_flag_disabled` | **PASS** | Natural page sort, `../`, `/etc`, `C:`, `\`, symlinks, encrypted entries, `.py`, mixed PDF+PNG, compression bomb, forged CRC, streaming budget overflow, caller SHA-256 check, and disabled pipeline guard verified. |
| `P3-L1-03` | Level 1 | Pure-Python validator vs real 14-page *Lokmat Samachar* PDF (read-only outside Git) | **PASS** | `ValidatedPDFSummary(page_count=14, pdf_version='1.3', size_bytes=17954608, sha256='ca9350...270')`. |
| `P3-L2-01` & `P3-L3-01` | Levels 2 & 3 | `test_l2_l3_end_to_end_pdf_and_zip_acquisition_dedup_conflict_and_rollback` on live PostgreSQL 16 (`5433`) | **PASS** | Full E2E direct 3-page PDF & 3-page natural-sorted ZIP workflows (`DirectUploadAdapter -> NewspaperAcquisitionService -> LocalNewspaperStorage + PG16`), private SHA-256 verified readback, idempotent dedup (`0` new jobs), SHA-256 conflict rejection (`DuplicateEditionConflictError`), and simulated flush failure triggering `storage.cleanup_orphans()` (`0` leftover files). |
| `P3-L4-01` | Level 4 | `test_l4_isolation_no_ocr_or_agpl_deps_in_api_requirements_and_no_upload_routes` | **PASS** | Verified zero `pymupdf`/`fitz`/`paddleocr`/`pytesseract` in `requirements.txt` or `sys.modules`, zero `/newspaper` HTTP routes exposed in FastAPI `app`, default `NEWSPAPER_PIPELINE_ENABLED=False`, private non-public storage path. |
| `P3-L4-02` | Level 4 | Full 28-file backend regression suite (`pytest tests\ -q --tb=short` with `NO_PROXY=127.0.0.1,localhost` on PG16 `5433`) | **PASS** | **`305 passed, 1 skipped, 0 failed`** (`test_newspaper_phase3.py`: `8 passed`; `test_newspaper_phase2.py`: `9 passed`; `test_alembic_migrations.py`: `38 passed`; all existing EUREKA modules green; `1` opt-in live Hermes test skipped cleanly). |

---

## 6. Known Limitations & Next Steps

1. **Pure-Python PDF `/ObjStm` Caveat:** Pure-Python `/Type /Pages /Count` inspection cannot traverse compressed object streams (`/ObjStm` in some PDF >= 1.5 files) until `custom_pdf_page_counter` is bound to an approved library such as permissive `pypdfium2` (`D11`).
2. **External HTTP Upload Endpoints Remain Gated:** Intentionally omitted until Phase 0 security findings (`S1`–`S10`, auth/CORS/RBAC) are reviewed and resolved.
3. **Recommended Next Gate (Phase 4 Preconditions):**
   - Formal legal approval of `pypdfium2` (or Artifex commercial license for PyMuPDF).
   - Completion of Phase 1 human-verified Hindi crop references and authentic Marathi broadsheet benchmarks (`mar+eng` vs `lang="mr"`) before selecting the OCR engine and implementing Phase 4 Celery `newspaper_ocr` dispatcher/worker infrastructure.
