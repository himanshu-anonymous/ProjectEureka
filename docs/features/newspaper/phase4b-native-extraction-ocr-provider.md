# Project EUREKA — Phase 4B: Native PDF Extraction & Real OCR Provider Integration (`phase4b-native-extraction-ocr-provider.md`)

**Branch:** `feature/newspaper-ingestion-ocr` (at `0d576ab`, uncommitted & unpushed)\
**Subsystem Location:** [backend/src/eureka/newspaper/](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper)\
**Phase Status:** **IMPLEMENTATION COMPLETE — REAL MARATHI ACCURACY & LIVE CLOUD EXECUTION BLOCKED** *(Native PDF text extraction, conservative Devanagari-safe usability gate, Google Document AI Enterprise OCR candidate adapter behind `BaseOCREngine`, worker pipeline integration, Phase 1 harness extensions, and all mocked/PG16 L1–L4 tests [`32 passed, 0 failed` + `pypdfium2` real *Lokmat Samachar* rejection verified] passed cleanly. Live GCP Document AI calls and real 4-publication Marathi OCR accuracy scoring remain **BLOCKED / NOT RUN** pending cloud data-processing authorization, GCP credentials, and authorized Marathi broadsheet samples + verified human ground truth.)*\
**Date:** 2026-12-14

---

## 1. Implemented Modules & Modified Files

### Added Modules & Manifests
- [backend/src/eureka/newspaper/pdf_text.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/pdf_text.py) — `NativePDFTextExtractor`, `PyPDFium2TextBackend` (lazy `pypdfium2` import, never fabricates page images), `PDFTextBackend` protocol, `PDFTextUsabilityConfig`, `TextUsabilityReasonCode`, `UsabilityDecision`, and `evaluate_native_text_usability()`.
- [backend/src/eureka/newspaper/ocr/document_ai.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/ocr/document_ai.py) — `DocumentAIOCREngine(BaseOCREngine)`, `DocumentAIConfig`, `DocumentAIClientProtocol`, `verify_processor_available()`, `extract_ordered_text_and_confidence()`, and `map_document_ai_error()`.
- [backend/requirements-newspaper-worker.txt](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/requirements-newspaper-worker.txt) — Isolated optional worker dependency manifest (`pypdfium2`, `google-cloud-documentai`), excluded from `backend/requirements.txt` and `backend/Dockerfile`.
- [backend/benchmarks/newspaper_ocr/engines/document_ai_engine.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/engines/document_ai_engine.py) — `DocumentAIBenchmarkEngine` wrapping `DocumentAIOCREngine` inside the existing Phase 1 harness (`confidence_scale="engine_native_non_comparable"`).
- [backend/benchmarks/newspaper_ocr/scripts/run_marathi_pilot.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/scripts/run_marathi_pilot.py) — Reproducible 4-publication (`loksatta`, `lokmat_marathi`, `sakal`, `maharashtra_times`) ~12-page pilot + full-edition readiness checker, `PDF_TEXT` vs `OCR` accuracy separator, and Document AI pricing estimator (`$1.50/1k` >1k free pages/month; `$0.60/1k` >5M).
- [backend/tests/test_newspaper_phase4b.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/tests/test_newspaper_phase4b.py) — L1 unit, L2 PG16 `5433` mocked Document AI retry/permanent failure integration, and L4 E2E `PDF_TEXT` direct persistence + OCR fallback tests (`6 tests`).

### Modified Files
- [backend/src/eureka/core/config.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/config.py) — Preserved `NEWSPAPER_PIPELINE_ENABLED=False` and `NEWSPAPER_OCR_ENGINE="mock"` defaults; added `NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=True`, `NEWSPAPER_OCR_EXTERNAL_ENABLED=False`, `GCP_PROJECT_ID=None`, `DOCUMENT_AI_LOCATION="asia-south1"`, `DOCUMENT_AI_PROCESSOR_ID=None`, `DOCUMENT_AI_PROCESSOR_VERSION=None`, `DOCUMENT_AI_TIMEOUT_SECONDS=60.0`.
- [backend/src/eureka/newspaper/processing.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/processing.py) & [tasks.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/tasks.py) & [\_\_init\_\_.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/__init__.py) — Integrated shared `NewspaperPageProcessor.execute_page_extraction()` (runs outside DB row locks between claim and CAS persist) and additive `document_ai` engine resolver behind `NEWSPAPER_OCR_EXTERNAL_ENABLED`.
- [docs/features/newspaper/decision.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/docs/features/newspaper/decision.md) (`D14`, `D15`, Section `E`) & [flow.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/docs/features/newspaper/flow.md) (`Section E`).

---

## 2. Dependency & Licensing Decisions

- **`backend/requirements.txt` and `backend/uv.lock` remain untouched** so the main FastAPI container (`backend/Dockerfile`) acquires zero PDF C libraries or Google Cloud SDK weight.
- **`pypdfium2` (`BSD-3-Clause / Apache-2.0`):** Selected over AGPL `pymupdf` for isolated worker PDF text extraction (`PyPDFium2TextBackend`). Verified via `pypdfium2 5.15.2` in isolated `venv311` with permissive bundled notices (`pdfium`, `freetype`, `harfbuzz`, `icu`, `libjpeg_turbo`, `libpng`, `libtiff`, `libopenjpeg`, `zlib`, `abseil`, `lcms`, `CC-BY-4.0`).
- **`google-cloud-documentai` (`Apache-2.0`):** Listed strictly in [requirements-newspaper-worker.txt](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/requirements-newspaper-worker.txt) and lazy-imported inside `DocumentAIOCREngine`.
- **`PyMuPDF` (`AGPL-3.0 / Commercial`):** Excluded from production runtime requirements pending any commercial license decision.

---

## 3. Native Text Usability Gate & Phase 1 Lesson Preservation

`evaluate_native_text_usability()` in [pdf_text.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/pdf_text.py) applies Unicode NFC normalization (`normalize_ocr_text`) and rejects non-empty PDF text layers when any conservative structural check fails:

1. `EMPTY_TEXT` — Empty or whitespace-only text.
2. `CORRUPTED_UNICODE_GLYPHS` — Unicode replacement (`U+FFFD`), Private Use Area (`U+E000..U+F8FF`), or invalid control bytes (`> 0.02`).
3. `VISUAL_ORDER_DEVANAGARI_CORRUPTION` — Leading dependent Devanagari matras/combining marks at token start (such as pre-base `ि` in `िदसंबर` / `पिरसीमन`) (`>= 3` hits or `> 0.02` token ratio) or consecutive vowel signs (`>= 3`).
4. `INSUFFICIENT_TEXT` — Non-whitespace chars `< 120` or meaningful words `< 20`.
5. `MISSING_WORD_SPACING` — Average token length `> 18.0`.
6. `EXCESSIVE_SYMBOL_NOISE` — Valid script ratio `< 0.55` or symbol noise `> 0.35`.
7. `FRAGMENTED_LAYOUT` — Single-char token ratio `> 0.45` or multiline average line length `< 8.0` (`>= 12` lines).
8. `LOW_TEXT_DENSITY` — Broadsheet density `< 12.0` non-whitespace chars per `100,000 pt^2`.

**Empirical Verification Against *Lokmat Samachar* PDF (`pypdfium2 5.15.2`, Outside Git):**
- Page `2`: `usable=False` (`VISUAL_ORDER_DEVANAGARI_CORRUPTION`, `12,063` chars, `243` leading-matra words, `ratio=0.1007`)
- Page `4`: `usable=False` (`VISUAL_ORDER_DEVANAGARI_CORRUPTION`, `4,851` chars, `97` leading-matra words, `ratio=0.0978`)
- Page `12`: `usable=False` (`VISUAL_ORDER_DEVANAGARI_CORRUPTION`, `5,074` chars, `99` leading-matra words, `ratio=0.1061`)
- Page `13`: `usable=False` (`VISUAL_ORDER_DEVANAGARI_CORRUPTION`, `14,888` chars, `242` leading-matra words, `ratio=0.0835`)

All 4 pages cleanly route to full-page OCR without repeating Phase 1's false-positive `TEXT_USABLE` verdict, without vector/article clipping hacks, and without conflating Hindi and Marathi lexicons.

---

## 4. Document AI Authorization, Residency & Error Boundaries

- **Five-Gate Opt-In Requirement for Live Calls:** `NEWSPAPER_PIPELINE_ENABLED=True`, `NEWSPAPER_OCR_ENGINE="document_ai"`, complete `GCP_PROJECT_ID`/`DOCUMENT_AI_LOCATION`/`DOCUMENT_AI_PROCESSOR_ID`, valid GCP ADC runtime credentials (never stored in repo), AND `NEWSPAPER_OCR_EXTERNAL_ENABLED=True`.
- **Data Residency & Retention Review Required Before Production:** Default region is `DOCUMENT_AI_LOCATION="asia-south1"` (Mumbai, verified supported for Enterprise Document OCR per Google Cloud docs). Online `process_document` requests do not require creating `gs://` batch storage buckets, whereas batch processing and GCP project audit/DPA/retention settings require formal legal & DGIPR data-processing sign-off before sending real newspapers to Google Cloud.
- **Logging & Privacy:** Adapter logs only `(page_number, edition_id, processor_id, location, mime_type)` and NEVER logs OCR extracted text or credentials.
- **Error Mapping (`map_document_ai_error`):**
  - *Retryable (`RetryableOCRError`):* `DeadlineExceeded` / `TimeoutError`, `ServiceUnavailable` (`503`), `ResourceExhausted` (`429`, `retry_after_seconds=30`), `InternalServerError` (`500`), `Aborted`.
  - *Non-Retryable (`NonRetryableOCRError`):* `PermissionDenied` (`403`), `Unauthenticated` / `DefaultCredentialsError` (`401`), `InvalidArgument` (`400`), `NotFound` (`404`), `FailedPrecondition`, missing/corrupt storage SHA-256, disabled external opt-in flag (`EXTERNAL_OCR_DISABLED`), or un-deployed processor version.

---

## 5. Evaluation Status & Marathi Benchmark Workflow (`BLOCKED`)

- Implemented via existing Phase 1 harness in [run_marathi_pilot.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/scripts/run_marathi_pilot.py) covering the planned **4-publication Marathi pilot** (`loksatta`, `lokmat_marathi`, `sakal`, `maharashtra_times` — ~12 pages total, ~3 representative pages per issue) plus full-edition throughput/storage and controlled 2x workload replay accounting.
- Verified documented Enterprise Document OCR reference rates: first `1,000` pages/month free; `$1.50 USD / 1,000 pages` (`1,000–5,000,000`); `$0.60 USD / 1,000 pages` (`> 5,000,000`), online sync limit `15` pages/request (satisfied naturally by per-page worker architecture).
- **Explicit Status:** **BLOCKED** for Marathi OCR accuracy, Document AI latency/cost actuals, and live cloud smoke verification until authorized Marathi issues for all 4 publications, human-verified ground truth transcriptions, and GCP cloud authorization + ADC credentials are supplied. Hindi *Lokmat Samachar* continues to be rejected as a Marathi accuracy dataset (`evaluate_marathi_pilot_readiness`).

---

## 6. Risk-Based Four-Level Test Results

| Level | Command / Check | Outcome | Observed Counts & Scope |
|---|---|---|---|
| **L1 + L2 + L3 + L4 (Targeted Suite on PG16 `5433`)** | `.\.venv\Scripts\python.exe -m pytest tests\test_newspaper_phase4b.py tests\test_newspaper_phase4a.py tests\test_newspaper_phase3.py tests\test_newspaper_phase2.py tests\test_outbox_worker.py -v --tb=short` | **PASS** | **`32 passed, 0 failed, 0 skipped`** (`test_newspaper_phase4b.py`: `6 passed`; `phase4a`: `6 passed`; `phase3`: `8 passed`; `phase2`: `9 passed`; `test_outbox_worker`: `3 passed`). Disposable `eureka_postgres` (`5433`) automatically torn down via `--profile full down -v`. |
| **L1 (`pypdfium2` Real PDF Gate Check)** | Isolated `venv311` `pypdfium2 5.15.2` -> `evaluate_native_text_usability()` on *Lokmat Samachar* pages `2, 4, 12, 13` | **PASS** | All `4` pages rejected cleanly (`VISUAL_ORDER_DEVANAGARI_CORRUPTION`). |
| **L1 (Benchmark CLI & Wrapper Check)** | `DocumentAIBenchmarkEngine.check_availability()` + `run_marathi_pilot.main([])` | **PASS** | Confirms fail-closed `ready=False` when uninstalled/disabled and `BLOCKED` (`rc=2`) without manifest. |
| **L1 (Existing Benchmark Harness Tests)** | `pytest backend/benchmarks/newspaper_ocr/tests/ -q` (`venv311`) | **PARTIAL (`19 passed, 1 skipped` before aborting heavy CPU subprocess inference)** | Runner, manifest, preprocessing, normalization, CER/WER metrics, and PDF inspector unit tests (`19 passed, 1 skipped`); stopped before heavy synthetic PaddleOCR subprocess run to avoid unnecessary CPU load (existing harness files untouched). |
| **L4 (Live Cloud Document AI Request)** | Real GCP `process_document` RPC call | **BLOCKED / NOT RUN** | Intentionally not executed: no GCP credentials/project configured and no cloud data-processing authorization supplied (`NEWSPAPER_OCR_EXTERNAL_ENABLED=False`). Mocked client serialization/retries verified instead (`test_l2_docai_adapter_retry_and_permanent_failure_with_pg16`). |
| **Full Backend Suite** | Entire `tests\` outside Newspaper/outbox | **NOT RE-RUN (Optimized Testing Policy)** | No shared infrastructure, Alembic migration, Celery routing, or FastAPI router was altered in Phase 4B beyond additive `config.py` optional fields (`311 passed, 1 skipped` baseline established cleanly in Phase 4A). |
