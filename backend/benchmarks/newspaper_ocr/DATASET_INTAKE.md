# Phase 1 Authorized Dataset Intake & Provenance Specification

This benchmark harness requires **at least three representative, legally authorized Marathi newspaper pages** (e.g. Loksatta, Lokmat, Sakal, Maharashtra Times) plus manually verified reference transcriptions before an initial production OCR engine can be selected.

> [!IMPORTANT]
> - Do **not** scrape paywalled publisher sites or bypass access controls.
> - Do **not** commit copyrighted full-page PDFs, rendered broadsheet images, or full reference transcriptions to Git.
> - Store all authorized benchmark files outside tracked source directories (for example: `C:\eureka_local_bench_data\` or another untracked local path) and pass the manifest path to `run_benchmark.py`.

## Required Representative Page Profiles

| Sample ID | Profile | Required Characteristics |
|---|---|---|
| `page_a_dense_marathi` | Page A — Dense Marathi layout | Multi-column broadsheet, dense Devanagari body text, small print, headlines, matras & conjuncts |
| `page_b_mixed_language` | Page B — Mixed Marathi + English | Devanagari + Latin text, numerals, dates, proper nouns, abbreviations |
| `page_c_complex_visual` | Page C — Visually complex layout | Photographs, advertisements, captions, callout boxes, varied font sizes |

Additionally, include PDF type diversity where available (or test PDF inspector separately on text-based, scanned, and hybrid PDFs):
- `text`: Digital-born PDF with selectable Unicode text layer
- `scanned`: Raster image-only PDF with no text layer
- `hybrid`: PDF with partial selectable text (e.g., masthead/headers) and scanned article images

## Directory Layout (Outside Git Repository)

```text
<BENCHMARK_DATA_ROOT>/
  manifest.json
  sources/
    page_a.pdf
    page_b.pdf
    page_c.pdf
  references/
    page_a.txt    # UTF-8 manually verified reference transcription
    page_b.txt
    page_c.txt
```

## Manifest Fields (`manifest.json`)

See `manifest.example.json` in this directory for the exact JSON schema:
- `dataset_name`, `authorization_owner`, `license_or_permission_ref`
- Per sample: `sample_id`, `profile`, `publication`, `edition_date`, `page_number`, `authorization_ref`, `pdf_path`, `sha256`, `pdf_type` (`text` | `scanned` | `hybrid`), `reference_text_path`, `render_dpi` (default `300`), `notes`.
