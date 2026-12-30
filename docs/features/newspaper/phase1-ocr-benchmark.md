# Project EUREKA — Phase 1: Newspaper OCR Feasibility Benchmark (`phase1-ocr-benchmark.md`)

**Branch:** `feature/newspaper-ingestion-ocr` (at `0d576ab`, zero commits/pushes)\
**Benchmark Harness Package:** `backend/benchmarks/newspaper_ocr/`\
**Phase Status:** **COMPLETE PARTIAL INVESTIGATION — BLOCKED FOR FINAL ACCURACY EVALUATION** *(Benchmark harness, cropper, subprocess isolation, L1/L2 synthetic verification, **`HINDI / DEVANAGARI LAYOUT BENCHMARK`** Stage A PDF forensics, full-page Tesseract `5.5.0 mar+eng` runs, identical-crop sequential `PaddleOCR mobile` vs `Tesseract 5.4.0 mar+eng & hin+eng` comparisons, AND isolated `PaddleOCR lang="hi"` model-resolution verification are complete; **Level 3 quantitative CER/WER evaluation, authentic Marathi-language broadsheet evaluation, and final OCR engine selection remain BLOCKED** awaiting human-verified reference transcriptions and authentic Marathi samples.)*\
**Date:** 2026-12-13 (Corrected & Updated with Identical-Crop `mar+eng` / `hin+eng` vs `PP-OCRv5` Evidence)

---

## 1. Objective

Produce empirical, reproducible evidence comparing candidate OCR engines and PDF text-layer extraction heuristics on representative Marathi newspaper pages before selecting the initial production OCR engine or finalizing production worker dependencies for Project EUREKA (`Phases 2–5`).

Evaluated components:
1. **PyMuPDF text-layer inspection & usability heuristics** (`TEXT_USABLE` vs `SCANNED_NO_TEXT` vs `HYBRID_INCOMPLETE`).
2. **PaddleOCR (`PP-OCRv5`, `lang="mr"`)** via `PaddleOCREngine(BaseOCREngine)`.
3. **Tesseract 5 (`mar+eng`)** via `TesseractOCREngine(BaseOCREngine)`.
4. **Rendering & non-destructive preprocessing** (`original`, `grayscale`, `contrast`, `adaptive_threshold`).

Strictly excluded in Phase 1: custom model training/fine-tuning, Gemini/external LLM calls, database tables/Alembic `007`, production FastAPI/Celery/MCC changes, or unauthorized scraping.

---

## 2. Dataset and Authorization Status

Per Phase 1 governance requirements (`B3`, `B12`), the comparative benchmark requires **at least three authorized Marathi newspaper pages** with manually verified UTF-8 reference transcriptions:
- **Page A (`dense_marathi`):** Dense multi-column Devanagari broadsheet layout (small print, headlines, body columns).
- **Page B (`mixed_marathi_english`):** Marathi + English mixed text, numbers, dates, abbreviations.
- **Page C (`visually_complex`):** Photographs, advertisements, captions, small callouts, irregular newspaper layout.

**Current Dataset Status:**
1. **Before real-PDF supply (Synthetic Harness Only):** No newspaper PDFs existed in the repository; only synthetic PNGs/PDFs verified L1/L2 harness mechanics.
2. **Real Trial Newspaper Issue Supplied — Classified as `HINDI / DEVANAGARI LAYOUT BENCHMARK` (2026-12-13, Outside Git):**
   - **Classification:** **`HINDI / DEVANAGARI LAYOUT BENCHMARK`** *(Evaluates shared Devanagari script `U+0900..U+097F` recognition and Indian broadsheet layout handling ONLY; **cannot** establish Marathi-specific OCR accuracy.)*
   - **Title / Edition:** *Lokmat Samachar — Nagpur Main*, Edition Date: `2026-12-04` (`14` pages, `17,954,608 bytes` = `17.12 MB`, `PDF 1.3`, producer `iLovePDF`)
   - **SHA-256:** `ca9350e3ca72babc7376317c76e6a7371315a0d0da4a7a99b9a7df65473d0270`
   - **Selected Pages Inspected & Rendered (`300 DPI`):** Page `2` (dense Devanagari editorial columns), Page `4` (mixed Hindi/Marathi/English business, tenders & classifieds — notably includes a Pune Marathi ad alongside Hindi/English boxes), Page `13` (Nagpur district columns + photographs/captions), Page `12` (ad-heavy stress test).
   - **Reference Transcriptions:** Candidate visually checked **unverified draft** files exist outside Git (`%LOCALAPPDATA%\eureka-ocr-bench\real_lokmat\references\*_DRAFT.txt`), explicitly guarded against using embedded PDF text. **Manual human verification is still required before computing CER/WER.**
3. **Separate Authentic Marathi Benchmark Dataset Requirement (Open Dependency):** Authorized representative **Marathi-language** newspaper pages covering (a) dense Marathi editorial content, (b) Marathi-English mixed content, and (c) visually complex photo/ad/caption layout must still be supplied and evaluated with `mar+eng` / Devanagari configurations.

**Controls Implemented Instead of Fabricating Metrics:**
- Strict manifest schema and intake instructions created in [DATASET_INTAKE.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/DATASET_INTAKE.md) and [manifest.example.json](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/manifest.example.json).
- [manifest.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/evaluation/manifest.py) enforces `authorization_owner`, `license_or_permission_ref`, per-sample `authorization_ref`, SHA-256 verification, path-traversal protection, and `pdf_type` validation.
- [run_benchmark.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/scripts/run_benchmark.py) explicitly sets `"benchmark_status": "BLOCKED"` whenever verified reference transcriptions are missing.
- **All CER/WER comparisons on real Marathi newspaper pages are marked BLOCKED below.** Synthetic PDFs/PNGs were used strictly to verify Level 1/Level 2 harness code and Level 2 language-pack inference.

---

## 3. Benchmark Hardware and Runtime Environments

- **Host OS:** Windows (`win32`, CPU-only benchmark verification; laptop/desktop workstation `LAPTOP-J7BSO6ND`)
- **Isolated Python Environments (kept outside repository & separate from `backend/.venv`):**
  - Python `3.11.17`: `%LOCALAPPDATA%\eureka-ocr-bench\venv311` (`894.9 MB` in `Lib\site-packages` vs `805.2 MB` in `backend\.venv`)
  - Python `3.12.15`: `%LOCALAPPDATA%\eureka-ocr-bench\venv312`
  - Ephemeral Linux containers (Tesseract 5 verification, repo benchmarks mounted read-only):
    - `docker.io/library/python:3.11-slim` (`Python 3.11.18`, Debian trixie/bookworm apt packages)
    - `docker.io/library/python:3.12-slim` (`Python 3.12.16`, Debian apt packages)
- **Model Cache Location (external, never inside repo):** `%LOCALAPPDATA%\eureka-ocr-bench\cache\paddlex\official_models\`

---

## 4. Candidate Engine & Library Versions

| Component | Version Tested (Python 3.11) | Version Tested (Python 3.12) | Model / Language Config |
|---|---|---|---|
| **PyMuPDF (`pymupdf`)** | `2.2` (MuPDF `1.28.6`) | `2.2` (MuPDF `1.28.6`) | Text layer + `300 DPI` PNG rasterizer |
| **PaddleOCR (`paddleocr`)** | `3.4.1` (`paddlex==3.4.3`) | `3.4.1` (`paddlex==3.4.3`) | `PP-OCRv5`, `lang="mr"`, `device="cpu"`, `enable_mkldnn=False` |
| **PaddlePaddle (`paddlepaddle`)** | `3.3.1` | `3.3.1` | CPU executor (oneDNN disabled due to PIR bug) |
| **Paddle Official Models (auto-fetched)** | `PP-OCRv5_server_det` + `devanagari_PP-OCRv5_mobile_rec` | Same cached weights | Total `91.98 MB` (`84.27 MB` det + `7.71 MB` rec) |
| **Tesseract CLI (`tesseract-ocr`)** | `5.5.0` (`leptonica-1.84.1`, Linux) | `5.5.0` (`leptonica-1.84.1`, Linux) | `tesseract-ocr-mar` + `tesseract-ocr-eng` (`--oem 3 --psm 3`) |
| **Python Wrapper (`pytesseract`)** | `0.3.13` | `0.3.13` | Subprocess CLI invocation |
| **Supporting (`pillow`, `numpy`, `psutil`, `pytest`)** | `13.0.0`, `2.4.6`, `7.2.2`, `9.2.0` | `13.0.0`, `2.5.5`, `7.2.2`, `9.2.0` | Exact isolated env snapshots |

---

## 5. Installation & Runtime Discovery Findings

1. **PaddlePaddle 3.3.1 + PaddleOCR 3.4.1 CPU PIR/oneDNN Crash (`onednn_instruction.cc:118`):**
   - **Observed Failure:** Default `PaddleOCR(lang="mr", ocr_version="PP-OCRv5", device="cpu")` failed on inference with:\
     `(Unimplemented) ConvertPirAttribute2RuntimeAttribute not support [pir::ArrayAttribute<pir::DoubleAttribute>] (at ..\paddle\fluid\framework\new_executor\instruction\onednn\onednn_instruction.cc:118)`
   - **Resolution Verified:** Explicitly passing `enable_mkldnn=False` (now the safe CPU default in [paddle_engine.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/engines/paddle_engine.py)) eliminated the crash on both Python `3.11.17` and Python `3.12.15`.
2. **HuggingFace Xet CAS Proxy TLS Blocker (`hf-xet`):**
   - `hf-xet` (`cas-server.xethub.hf.co`) failed behind the sandbox TLS proxy (`rustls_platform_verifier`: `InvalidCertificate(UnknownIssuer)`). Setting `HF_HUB_DISABLE_XET=1` fell back to standard HTTPS downloads (`requests`/`huggingface_hub`) without disabling TLS verification.
   - **Production implication:** OCR worker Docker images (`Phase 4`) should bake pinned model weights during trusted image build rather than downloading at worker runtime.
3. **PyMuPDF `2.2` Import Deprecation Warning:**
   - Importing `fitz` under `pymupdf==2.2` emits `FutureWarning: The fitz API is deprecated... Use import pymupdf instead.` Production code in Phase 2+ should import `pymupdf` directly.
4. **Windows Host Binary Status:**
   - Local Windows host does not have `tesseract.exe` installed on `PATH`; container tests on `python:3.11-slim` and `python:3.12-slim` verified native Linux `tesseract 5.5.0` + `mar+eng` cleanly (matching the target Docker deployment environment).

---

## 6. PDF Inspection & Text-Layer Evaluation Results

Implemented in [inspector.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/pdf/inspector.py):

| Synthetic Harness Page Type | Threshold / Signal Pattern | Observed Verdict (`Verdict`) | `use_embedded_text` | Real Newspaper Page Sample |
|---|---|---|---|---|
| **Text-based PDF** | `char_count >= 120`, `meaningful_word_count >= 20`, `spatial_text_coverage >= 0.08`, low corrupted ratio | `TEXT_USABLE` | `True` (can extract PyMuPDF NFC text) | **BLOCKED** (no authorized text PDF yet) |
| **Scanned image-only PDF** | `char_count == 0`, embedded raster image present | `SCANNED_NO_TEXT` | `False` (OCR required) | **BLOCKED** (no authorized scanned PDF yet) |
| **Hybrid PDF (text masthead + scanned body)** | Non-empty selectable header (`chars >= 120`, `words >= 20`) + large `image_coverage >= 0.25` with `text/image ratio < 0.35` | `HYBRID_INCOMPLETE` | `False` (OCR required) | **BLOCKED** (no authorized hybrid PDF yet) |
| **Corrupt / Missing / Bad Page** | Non-PDF bytes, missing path, page `> len(doc)` | Controlled `PDFInspectionError` | N/A | Verified in L1 tests |

**Documented Limitations:** Page-level heuristics cannot distinguish an editorial layout with one legitimate full-page photograph plus short text from a hybrid page with scanned body columns, nor can they detect small text burned into embedded photo captions without full OCR or region layout detection (deferred beyond V1).

---

## 7. Rendering and Preprocessing Configurations Evaluated

Implemented in [inspector.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/pdf/inspector.py) (`render_pdf_page`, `72..600 DPI` guarded, `300 DPI` baseline) and [pipeline.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/preprocessing/pipeline.py):

| Variant | Operation | Original PNG Preserved? | Target Devanagari Consideration |
|---|---|---|---|
| `original` | Unmodified 300 DPI RGB PNG copy | Yes (raises `ValueError` if output overwrites source) | Preserves greyscale anti-aliasing on thin matras & shirorekha |
| `grayscale` | PIL `ImageOps.grayscale` (`L`) | Yes | Reduces chroma noise without binarization loss |
| `contrast` | Grayscale + `ImageEnhance.Contrast(1.35)` | Yes | Enhances faded newsprint ink vs paper background |
| `adaptive_threshold` | Integral-image local-mean binary (`window=31, offset=12`) | Yes | Binarizes uneven scan lighting; risk of breaking thin strokes/matras — must be judged via L3 CER |

---

## 8. Character Error Rate (CER) Results

**Normalization Rules Applied Deterministically (`NormalizationRuleSet`):**
1. Canonical Unicode `NFC` (`unicodedata.normalize("NFC", text)`). *(Raw engine output is saved separately before evaluation normalization.)*
2. Strip zero-width formatting characters (`U+200B`, `U+200C`, `U+200D`, `U+FEFF`) for score parity.
3. Collapse consecutive whitespace (`\s+ -> " "`) and strip leading/trailing whitespace.
4. Formula: $\text{CER} = (S + D + I) / N_{\text{ref\_chars}}$ via Levenshtein DP (`metrics.py`).

**Comparison Results on Representative Marathi Newspaper Pages:**

| Sample ID | Profile | Variant | PyMuPDF Text Layer CER | Tesseract 5 (`mar+eng`) CER | PaddleOCR (`PP-OCRv5`, `mr`) CER | Status |
|---|---|---|---|---|---|---|
| Page A | Dense Devanagari multi-column | `original` / `grayscale` / `contrast` / `adaptive_threshold` | N/A | N/A | N/A | **BLOCKED — awaiting authorized Page A & reference** |
| Page B | Mixed Marathi + English | `original` / `grayscale` / `contrast` / `adaptive_threshold` | N/A | N/A | N/A | **BLOCKED — awaiting authorized Page B & reference** |
| Page C | Photos, ads, captions | `original` / `grayscale` / `contrast` / `adaptive_threshold` | N/A | N/A | N/A | **BLOCKED — awaiting authorized Page C & reference** |

*(Level 1 deterministic `compute_cer` tests passed against known Devanagari edit strings; Level 3 real-page accuracy remains unmeasured.)*

---

## 9. Word Error Rate (WER) Results

Formula: $\text{WER} = (S_w + D_w + I_w) / N_{\text{ref\_words}}$ over whitespace tokens after `NormalizationRuleSet`.

| Sample ID | Profile | PyMuPDF Text Layer WER | Tesseract 5 (`mar+eng`) WER | PaddleOCR (`PP-OCRv5`, `mr`) WER | Status |
|---|---|---|---|---|---|
| Page A | Dense Devanagari multi-column | N/A | N/A | N/A | **BLOCKED — awaiting authorized dataset** |
| Page B | Mixed Marathi + English | N/A | N/A | N/A | **BLOCKED — awaiting authorized dataset** |
| Page C | Photos, ads, captions | N/A | N/A | N/A | **BLOCKED — awaiting authorized dataset** |

---

## 10. Reading-Order Assessment

Evaluated qualitatively via `READING_ORDER_RUBRIC` (`1..5`, defined in `metrics.py`):
- **Tesseract 5 (`--psm 3`):** **BLOCKED** pending Page A/B/C broadsheet columns.
- **PaddleOCR (`PP-OCRv5` line sorting):** **BLOCKED** pending Page A/B/C broadsheet columns.

---

## 11. Completeness Assessment

Evaluated qualitatively via `COMPLETENESS_RUBRIC` (`1..5`, defined in `metrics.py`):
- **Tesseract 5 (`mar+eng`):** **BLOCKED** pending Page A/B/C broadsheets.
- **PaddleOCR (`PP-OCRv5`, `lang="mr"`):** **BLOCKED** pending Page A/B/C broadsheets.

---

## 12. Runtime and Resource Consumption (Measured Level 2 Probes Only)

*(Note: Measured on a clean `1100x220 px` synthetic Devanagari + English + digits banner PNG `महाराष्ट्र शासन २०२६ MUMBAI` solely to verify L2 real inference, runtime telemetry, and memory instrumentation. Broadsheet `300 DPI` pages will take substantially longer and consume more RAM.)*

| Metric (Measured on `1100x220` Synthetic Devanagari Probe) | PaddleOCR `3.4.1` (`PP-OCRv5`, `mr`, CPU, `enable_mkldnn=False`, Win Py 3.11) | Tesseract `5.5.0` (`mar+eng`, `--oem 3 --psm 3`, Linux Container Py 3.11) |
|---|---|---|
| **Probe Output Text** | `महाराष्ट्र शासन २०२६ MUMBAI` (`line_count=1`) | `महाराष्ट्र शासन २०२६ MUMBAI` (`line_count=1`) |
| **Inference Runtime (`runtime_ms`)** | `6432.77 ms` | `347.39 ms` |
| **Model Load Time (`model_load_ms`)** | `720.91 ms` (warm cache; `27485.88 ms` cold init) | Subprocess per call (`0` persistent Python RAM) |
| **Peak Python Alloc (`peak_tracemalloc_mb`)** | `9.997 MB` | `0.895 MB` |
| **Process RSS Delta (`rss_delta_mb`)** | `25.234 MB` | `2.246 MB` |
| **Cached Model Weights Disk Size** | `91.98 MB` (`PP-OCRv5_server_det` `84.27 MB` + `devanagari_PP-OCRv5_mobile_rec` `7.71 MB`) | System `tessdata` APT packages (`eng`, `mar`, `osd`) |
| **Engine-Native Confidence (Non-Comparable)** | `0.9586` (`paddle_0_to_1_non_comparable`) | `89.75` (`tesseract_0_to_100_non_comparable`) |

---

## 13. Python 3.11 / 3.12 Compatibility Matrix

| Runtime & Engine Matrix | Install Command / Image | PyMuPDF | Engine Import & Avail Check | Full Benchmark Pytest Suite | Result |
|---|---|---|---|---|---|
| **Python `3.11.17` (Windows venv) + PaddleOCR** | `uv pip install "pymupdf>=1.24.0" ... "paddlepaddle>=3.0.0" "paddleocr>=3.0.0"` | `2.2` | `paddleocr=3.4.1`, `paddle=3.3.1` | `22 passed, 1 skipped` (`16.90s`; Tesseract skipped on host) | **PASS** |
| **Python `3.12.15` (Windows venv) + PaddleOCR** | Same isolated spec in `venv312` | `2.2` | `paddleocr=3.4.1`, `paddle=3.3.1` | `22 passed, 1 skipped` (`59.10s`; Tesseract skipped on host) | **PASS** |
| **Python `3.11.18` (Linux `python:3.11-slim`) + Tesseract 5** | `apt-get install tesseract-ocr tesseract-ocr-mar tesseract-ocr-eng` + `pip install pymupdf ... pytesseract` | `2.2` | `tesseract 5.5.0` (`mar`, `eng`, `osd`) | `22 passed, 1 skipped` (`3.92s`; Paddle skipped in slim container) | **PASS** |
| **Python `3.12.16` (Linux `python:3.12-slim`) + Tesseract 5** | Same in `python:3.12-slim` | `2.2` | `tesseract 5.5.0` (`mar`, `eng`, `osd`) | `22 passed, 1 skipped` (`9.68s`; Paddle skipped in slim container) | **PASS** |

---

## 14. Per-Page Failures & Controlled Error Testing

- **Missing PDF / Corrupt PDF / Out-of-range Page / Bad DPI (`40`):** Verified controlled `PDFInspectionError` (`test_pdf_inspector.py`).
- **Missing Input Image:** Both `TesseractOCREngine` and `PaddleOCREngine` return `OCRExecutionResult(success=False, error=...)` without throwing (`test_ocr_engines.py`).
- **Missing Binary (`tesseract` absent):** `TesseractOCREngine.check_availability()` returns `{"available": False, ...}` cleanly (`test_ocr_engines.py`).
- **Original PNG Preservation Guard:** `apply_preprocessing()` raises `ValueError` if a non-`original` variant targets the original file path (`test_manifest_and_preprocessing.py`).
- **Missing Reference Transcription:** `run_benchmark_on_manifest()` returns `benchmark_status="BLOCKED"` rather than computing bogus accuracy scores (`test_benchmark_runner.py`).
- **Initial PaddlePaddle CPU Defect Observed & Resolved:** Without `enable_mkldnn=False`, `paddlepaddle==3.3.1` failed on CPU oneDNN PIR instruction; resolved and covered by pytest.

---

## 15. Known Limitations

1. **No Real Marathi Newspaper Accuracy Comparison Yet (Critical Blocker):** Synthetic PNGs prove language-pack execution only; they do not capture broadsheet newsprint noise, tight column gutters, touching Devanagari matras, 8pt captions, or mixed ad/editorial layouts.
2. **Tesseract Evaluated in Linux Container Only on Host Machine:** Host Windows lacked `tesseract.exe`, whereas production deployment targets Linux containers (`python:3.12-slim`), making Linux container verification directly representative for deployment runtime.
3. **Cold CPU PaddleOCR Inference Speed (`~6.4s` on `1100x220`):** A full `300 DPI` broadsheet (~`4000x6000 px`) on CPU with `PP-OCRv5_server_det` may require substantial per-page CPU time (`30–120s+` estimated; unmeasured until Page A/B/C are tested) and worker memory tuning (`worker_prefetch_multiplier=1`).
4. **Confidence Score Non-Comparability:** PaddleOCR (`0.0..1.0` mean line score) and Tesseract (`0..100` word confidence) cannot be directly compared mathematically.

---

## 16. Final Recommendation

**NO ENGINE SELECTED YET — STATUS: `BLOCKED` ON AUTHORIZED MARATHI BENCHMARK DATASET.**

Both candidate stacks (`Tesseract 5.5.0 mar+eng` and `PaddleOCR 3.4.1 PP-OCRv5 lang="mr"`) are now verified installable and functional on both Python `3.11` and Python `3.12`, and the reproducible benchmark harness is ready under `backend/benchmarks/newspaper_ocr/`.

**Required Next Action to Unblock Phase 1 Engine Selection (before Phase 2/Phase 4 OCR worker packaging):**
1. Supply 3+ legally authorized representative Marathi newspaper pages (`Page A`, `Page B`, `Page C`) + manually verified UTF-8 `.txt` reference transcriptions outside tracked source folders using [manifest.example.json](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/manifest.example.json).
2. Execute:
   ```powershell
   python -m newspaper_ocr.scripts.run_benchmark --manifest <private_dir>/manifest.json --work-dir <temp_dir>/run1 --output-report <temp_dir>/report.json
   ```
   *(inside an environment having both `tesseract 5.5.0 [mar+eng]` and `paddleocr 3.4.1 [PP-OCRv5]`)*
3. Review measured CER, WER, reading-order (`1..5`), completeness (`1..5`), full-page `300 DPI` runtime, and peak RAM, then record the evidence-backed engine selection in `decision.md` (`D6`).

---

## 17. `HINDI / DEVANAGARI LAYOUT BENCHMARK` Findings (*Lokmat Samachar — Nagpur Main*, 2026-12-04) & Identical-Crop Comparison

All source PDFs, `300 DPI` PNG renders (`4105x6497 px`), Stage B crops, candidate draft reference sheets, isolated `tessdata_fast` files, logs, and raw/NFC OCR outputs are stored strictly outside Git under `%LOCALAPPDATA%\eureka-ocr-bench\`.

### 17.1 Stage A — All-Page PyMuPDF Inspection & Candidate Heuristic Evidence (Zero OCR)

Summary across selected pages (full 14-page metrics saved outside Git in `all_pages_inspection.json`; Pages 1..14 scanned in `50–1443 ms/page`):

| Page | Profile | Current `inspector.py` Verdict | Embedded Chars / Words (`text_cov`) | Avg Devanagari Token Len (`>=20` ch) | Visual Short-`ि` / Split-`ो` / Broken Reph | Vector Paths (`drawings`) | `img_cov` | Benchmark Evidence |
|---|---|---|---|---|---|---|---|---|
| **P01** | Front page | `SCANNED_NO_TEXT` | `158` / `17` (`0.013`) | — | — | — | `0.854` | Front page rasterized; OCR triggered. |
| **P02** | Dense Devanagari multi-column | `TEXT_USABLE` *(Observed False Positive)* | `12,063` / `722` (`0.505`) | **`17.47`** (`263`) | `286` / `107` / `28` | `1,107` | `0.192` | Missing word spaces + visual-order `ि`/reph corruption (`"िदसंबर2026"`, `"पिरसीमनिवशेष"`). |
| **P04** | Business, tenders & classifieds | `TEXT_USABLE` *(Observed False Positive)* | `4,851` / `298` (`0.176`) | **`18.20`** (`114`) | `123` / `45` / `5` | **`16,891`** | `0.083` | Lower half (`y=2000..6000`) holds `16,763` vector drawing paths; embedded text (`167` lines) only extracted upper-page text while omitting tender notices & classifieds (`1,056` lines / `23,424` chars extracted by full-page Tesseract). *(Observed extraction gap; exact ground-truth completeness percentage unmeasured without verified P04 reference.)* |
| **P12** | Ad-heavy stress test | `HYBRID_INCOMPLETE` | `5,074` / `244` (`0.207`) | **`22.74`** (`113`) | `106` / `38` / `16` | `2,666` | `0.687` | Ad-heavy page correctly flagged (`8,031` image slices). |
| **P13** | Nagpur district + photos/captions | `TEXT_USABLE` *(Observed False Positive)* | `14,888` / `903` (`0.567`) | **`17.88`** (`321`) | `311` / `71` / `37` | `61` | `0.154` | Embedded fonts (`Hind`, `Poppins`) encode visual glyph order & concatenated tokens (`"नागपुरिजला"`). |

**Heuristic Evidence (Candidate Rules Only — Not Production-Modified Yet):** Relying on `corrupted_symbol_ratio == 0.000` (PUA/`U+FFFD`) + `chars >= 120` produced observed false-positive `TEXT_USABLE` verdicts on P02, P04, and P13. Candidate indicators — high Devanagari token length, leading-`ि` / split-`ो` / broken reph counts, low spatial text coverage, and high `vector drawings` density — are logged as candidate rules to evaluate false-positive and false-negative rates across multiple Marathi and Hindi layouts before any production extraction code is altered.

### 17.2 Preserved Full-Page `300 DPI` Runs (`4105x6497 px`) & Earlier Crash Record

| Engine & Execution Environment | P02 | P04 | P13 | P12 | Outcome |
|---|---|---|---|---|---|
| **Tesseract `5.5.0` (`mar+eng`, Linux `python:3.11-slim` container, `--oem 3 --psm 3`)** | `138.7s` / `15,329` ch / `182` lines / `conf=87.05` | `165.6s` / `23,424` ch / `836` lines / `conf=89.01` | `106.7s` / `18,241` ch / `423` lines / `conf=90.95` | `39.1s` / `9,651` ch / `225` lines / `conf=89.12` | **Completed & Preserved**; captured P04 tender notices & P13 headlines, showed cross-column horizontal interleaving and tight Col 1 garble (`"ame erg fee..."` on P02). *(Full-page metrics kept separate from crop metrics.)* |
| **PaddleOCR `3.4.1` (`PP-OCRv5_server_det` + `devanagari_PP-OCRv5_mobile_rec`, `enable_mkldnn=False`, Windows CPU)** | **CRASHED (`-1073741819` / `0xC0000005` Access Violation)** at `paddlex/.../static_infer.py:261` after `max_side_limit=4000` resize | Not run | Not run | Not run | **FAILED.** Quadrant `2050x2200` probe also exceeded `4m44s` (`>582` CPU s) without completing. Full-page PaddleOCR CPU execution discontinued to protect host stability. |

### 17.3 Identical-Crop Comparison (`Stage B/C/D`, Same Saved PNG Pixels, Windows CPU Host)

All engines below processed the **exact same saved PNG files** inside isolated child subprocesses ([subprocess_ocr.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/scripts/subprocess_ocr.py)) sequentially on Windows CPU:
- **Crop Specs ([crops.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/benchmarks/newspaper_ocr/preprocessing/crops.py)):**
  - `p02_r1_dense_devanagari`: `(120, 460, 1120, 1840)` (`1120x1840` at `300 DPI`; `747x1227` at `200 DPI`)
  - `p04_r1_mixed_tender_classified`: `(120, 2800, 1280, 1900)` (`1280x1900` at `300 DPI`)
  - `p13_r1_nagpur_photo_columns`: `(1220, 350, 1260, 1600)` (`1260x1600` at `300 DPI`) — **visually verified via PNG inspection** to contain the entire kicker (`"अपराध नाकाबंदी एप्प से उजागर हुआ फर्जीवाड़ा"`) and full oversized headline (`"फर्जी नंबर प्लेट से रेत की तस्करी"`) above the photo (`p02_r1` and `p04_r1` have minor right-edge clipping of adjacent columns outside the core crop).
- **Exact Verified Tool & Data Versions:**
  - **PaddleOCR:** `paddleocr==3.4.1`, `paddlepaddle==3.3.1`, `PP-OCRv5_mobile_det` + `devanagari_PP-OCRv5_mobile_rec`, `cpu_threads=2`, `enable_mkldnn=False`, `device="cpu"`.
  - **Isolated Tesseract (when Docker pipe returned HTTP `500`):** `tesseract v5.4.0.20240606` (`leptonica-1.84.1`, `--oem 3 --psm 3`), `tesseract-ocr/tessdata_fast` (`eng.traineddata` `4,113,088 B` sha256 `7d4322b...`, `mar.traineddata` `2,118,233 B` sha256 `0ba3f2d...`, `hin.traineddata` `1,122,751 B` sha256 `4c73ffc...`), verified via precheck before inference.

| Identical Crop (`Actual DPI`) | Engine & Config | Wall / Infer Time | Peak `tracemalloc` / RSS Δ | Chars / Lines | Native Conf *(Non-Comparable)* | Key Qualitative Comparison on Same Pixels |
|---|---|---|---|---|---|---|
| `p02_r1` (`300 DPI`) | PaddleOCR Mobile (`mr`) | `54.3s` / `41.5s` | `85.2 MB` / `55.3 MB` | `1,671` / `132` | `0.9657` (`0..1`) | Clean body Devanagari (`"मनोज कुमार..."`), zero `"UAT"` errors; fragmented lines & Col 1/2 Y-interleaving (`(१३2वां`). |
| `p02_r1` (`300 DPI`) | Tesseract `5.4.0` (`mar+eng`) | `10.8s` / `6.6s` | `~0.9 MB` / `12.0 MB` | `1,701` / `55` | `90.34` (`0..100`) | Preserved clean **column-by-column reading order** (Col 1 complete before Col 2) and numbers (`1951-52`, `132वां`, `816`); Marathi lexical substitutions on Hindi (`"नर्ड दिल्ली"`, `"UAT थी"`, `"aici"`). |
| `p02_r1` (`300 DPI`) | Tesseract `5.4.0` (`hin+eng`) | `10.2s` / `7.3s` | `~0.9 MB` / `11.4 MB` | `1,702` / `55` | `92.04` (`0..100`) | Clean Hindi words (`"भरमार थी"`) & clean column order, **but dropped `'1'` in numerals (`1951-52 -> 95-52`, `132 -> 3207`, `816 -> 86`) and inserted ZWJ** despite highest confidence (`92.04`). |
| `p02_r1` (`200 DPI`) | PaddleOCR Mobile (`mr`) | `37.1s` / `23.2s` | `36.8 MB` / `32.2 MB` | `1,672` / `54` | `0.9509` (`0..1`) | Coalesced `54` coherent lines, `1.8×` faster / `2.3×` lower `tracemalloc`; slightly more conjunct/matra drops (`"नि्वाचित"`). |
| `p02_r1` (`200 DPI`) | Tesseract `5.4.0` (`mar+eng` / `hin+eng`) | `8.8s` (`6.6s`) / `10.2s` (`7.5s`) | — / `6.7` / `7.5 MB` | `1,692` / `1,693` (`54` lns) | `90.38` / `92.32` | Consistent speed/column order across `200 DPI` & `300 DPI`; same `mar` vs `hin` digit-drop behavior. |
| `p04_r1` (`300 DPI`) | PaddleOCR Mobile (`mr`) | `96.9s` / `83.9s` | `99.2 MB` / `64.5 MB` | `2,981` / `260` | `0.9311` (`0..1`) | Strong mixed EN+Devanagari+Marathi classified recognition (`८० लाखांचा फ्लॅट`), mixed horizontal box interleaving. |
| `p04_r1` (`300 DPI`) | Tesseract `5.4.0` (`mar+eng`) | `16.1s` / `13.1s` | — / `12.9 MB` | `2,637` / `76` | `83.77` (`0..100`) | Preserved Marathi classified (`"पुण्यात रिअल इस्टेट... ८० लाखांचा फ्लॅट"`), English & phone numbers (`1,614 sq. ft.`, `9370871626`); occasional short Hindi drops (`"wie"`). |
| `p04_r1` (`300 DPI`) | Tesseract `5.4.0` (`hin+eng`) | `14.0s` / `11.4s` | — / `13.6 MB` | `2,652` / `76` | `79.84` (`0..100`) | Corrupted numerals/English (`301 -> 50)`, `1,614 -> ,64`, `9370871626 -> 937087 626`, `८० -> co`). |
| `p13_r1` (`300 DPI`) | PaddleOCR Mobile (`mr`) | `49.9s` / `37.8s` | `81.9 MB` / `54.1 MB` | `1,353` / `122` | `0.9577` (`0..1`) | Read body + caption + `"उपविभागीय"`, **but omitted both kicker (`अपराध नाकाबंदी...`) & oversized headline (`फर्जी नंबर प्लेट से रेत की तस्करी`) verified inside PNG**; mixed `1२` digits. |
| `p13_r1` (`300 DPI`) | Tesseract `5.4.0` (`mar+eng`) | `8.9s` / `5.9s` | — / `11.0 MB` | `1,442` / `39` | `91.88` (`0..100`) | **Captured headline + body + photo caption in clean column order** + preserved digits (`12 चक्का`, `एमएच-36/एए-4104`); dropped 4 chars on `"उपविभागीय" -> "भागीय"` and clipped kicker start (`"Lupe"`). |
| `p13_r1` (`300 DPI`) | Tesseract `5.4.0` (`hin+eng`) | `7.1s` / `4.7s` | — / `11.1 MB` | `1,437` / `39` | `91.76` (`0..100`) | Captured headline & column order, **but dropped `'1'` in vehicle IDs (`4104 -> 404`, `4105 -> 405`, `12 -> 2`)** — critical operational risk for government intelligence! |

### 17.4 Updated Four-Level Status Summary (After Identical-Crop Verification)
- **Level 1 (`PASS`):** Unit/harness tests (`test_crop_and_subprocess_runner.py`, normalization, CER/WER, manifest, PDF heuristics) passing.
- **Level 2 (`PASS` across 3 explicit sub-checks):**
  1. PaddleOCR regional mobile inference (`PP-OCRv5_mobile_det` + `devanagari_PP-OCRv5_mobile_rec`): **PASS** (`4` sequential child runs). *(Full-page `PP-OCRv5_server_det` Windows crash `0xC0000005` recorded as genuine environment/model limitation.)*
  2. Tesseract full-page inference (`5.5.0 mar+eng`, Linux container): **PASS** (`4` preserved runs).
  3. Identical-crop Tesseract comparison (`5.4.0.20240606 mar+eng` + `hin+eng`, isolated Windows host `tessdata_fast`): **PASS** (`8` sequential child runs on exact same saved crop PNGs). *(Docker Desktop `http://.../pipe/dockerDesktopLinuxEngine` HTTP 500 documented transparently; Linux container identical-crop run unnecessary once isolated Windows binary succeeded.)*
- **Level 3 (`BLOCKED`):** Real-world CER/WER calculation & Marathi broadsheet evaluation remain **BLOCKED** pending human verification of candidate crop references and supply of authentic Marathi-language broadsheet samples.
- **Level 4 (`PASS`):** Zero edits to production EUREKA modules (`backend/src/eureka/*` for OCR, `backend/alembic/*`, `frontend/MCC/*`); zero source PDFs, renders, crops, OCR outputs, candidate reference drafts, or model weights in Git.

### 17.5 Isolated `PaddleOCR` `lang="hi"` Model-Resolution Verification (`2026-12-13`)
- **Purpose:** Verify whether `PaddleOCR(..., lang="hi")` resolves a different recognition checkpoint than `lang="mr"` under `ocr_version="PP-OCRv5"`.
- **Source Inspection:** In installed `paddleocr/_pipelines/ocr.py` (`lines 397–504`), both `"hi"` and `"mr"` belong to `DEVANAGARI_LANGS` and map to the same normalized `rec_lang = "devanagari"`.
- **Single Small-Crop Subprocess Run (`pad_lang_hi_small_verify` on `p02_r1_hi_verify_small.png`, `747x480 px`, `200 DPI`):**
  - Config: `lang="hi"`, `ocr_version="PP-OCRv5"`, `cpu_threads=2`, `enable_mkldnn=False`, `device="cpu"`.
  - Instantiated models logged by PaddleX: `('PP-OCRv5_server_det', None)` (in this specific `lang="hi"` isolated small-crop check where mobile det override wasn't passed, without crashing on the `747x480` thumbnail) and **`('devanagari_PP-OCRv5_mobile_rec', None)`**.
  - Outcome: `return_code=0`, `success=True`, `wall_runtime_ms=29292.69`, `runtime_ms=19386.12`, `line_count=45`, `mean_confidence=0.9586`, `peak_tracemalloc_mb=14.51`, `rss_delta_mb=38.98`.
  - Conclusion: Confirmed empirically and by source inspection that `PaddleOCR PP-OCRv5` routes both `lang="hi"` and `lang="mr"` through `devanagari_PP-OCRv5_mobile_rec`. Remaining candidate reference drafts (`p02_r1_candidate_ref_DRAFT.txt`, `p04_r1_candidate_ref_DRAFT.txt`, `p13_r1_candidate_ref_DRAFT.txt`) remain outside Git under `<LOCAL_BENCHMARK_DATASET_ROOT>/real_lokmat/references/` awaiting human verification before computing quantitative CER/WER.
