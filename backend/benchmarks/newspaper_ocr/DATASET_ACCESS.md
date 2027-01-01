# Newspaper Dataset Access & Persistent Catalog Guide (`DATASET_ACCESS.md`)

## 1. Authoritative Dataset Root Configuration

Original newspaper PDFs live **outside the Git repository** (on the user's configured Google Drive for Desktop local Windows mount). Never copy copyrighted broadsheets into `ProjectEureka`.

Configure the read-only source path via environment variable or CLI flag:

```powershell
$env:EUREKA_NEWSPAPER_DATASET_ROOT = "<YOUR_LOCAL_WINDOWS_DATASET_PATH>"
# Optional override for catalog outputs (default: %LOCALAPPDATA%\EUREKA_DATASET_CATALOG):
$env:EUREKA_DATASET_CATALOG_DIR    = "$env:LOCALAPPDATA\EUREKA_DATASET_CATALOG"
```

**Immutable Originals Rule:** Files under `EUREKA_NEWSPAPER_DATASET_ROOT` are strictly **read-only**. Inventory commands never move, rename, edit, overwrite, or delete source PDFs.

## 2. Three Inventory Modes (Safe for Large Streamed Google Drive Collections)

Use a Python runtime with `pypdfium2` installed (`%LOCALAPPDATA%\eureka-ocr-bench\venv311\Scripts\python.exe`):

1. **Mode 1 — `discovery` (DEFAULT — zero PDF opens / zero Drive hydration):**
   Scans filesystem stat metadata only (`relative_path`, filename, size, `mtime`, parent folder, candidate publication/language/regional edition, candidate date). Never opens PDFs, never hydrates streamed Drive files, never renders, never runs OCR, and never computes bulk SHA-256:
   ```powershell
   & "$env:LOCALAPPDATA\eureka-ocr-bench\venv311\Scripts\python.exe" backend\benchmarks\newspaper_ocr\tools\build_dataset_catalog.py --dataset-root "<YOUR_LOCAL_WINDOWS_DATASET_PATH>"
   ```

2. **Mode 2 — `selective` (Inspect ONLY chosen candidate PDFs):**
   Inspects page counts/dimensions/readability via `pypdfium2` strictly for matched targets (`--publication`, `--doc-id`, or `--candidate-list`), caches metadata in SQLite, and skips unchanged cached files on repeat runs:
   ```powershell
   & "$env:LOCALAPPDATA\eureka-ocr-bench\venv311\Scripts\python.exe" backend\benchmarks\newspaper_ocr\tools\build_dataset_catalog.py --mode selective --publication loksatta --publication sakal
   ```

3. **Mode 3 — `full` (Explicit full-corpus Pass 2 inspection — never default):**
   ```powershell
   & "$env:LOCALAPPDATA\eureka-ocr-bench\venv311\Scripts\python.exe" backend\benchmarks\newspaper_ocr\tools\build_dataset_catalog.py --mode full
   ```

Optional selective SHA-256 on benchmark picks only:
```powershell
& "$env:LOCALAPPDATA\eureka-ocr-bench\venv311\Scripts\python.exe" backend\benchmarks\newspaper_ocr\tools\build_dataset_catalog.py --mode discovery --hash-doc-id <DOC_ID>
```

## 3. Persistent Catalog & Output Locations

Stored outside Git under `%LOCALAPPDATA%\EUREKA_DATASET_CATALOG\`:
- `dataset_catalog.sqlite` (`catalog_metadata`, `publications`, `documents`, `pages`, `inventory_errors`, `benchmark_selection`)
- `inventory_summary.json`, `inventory_summary.md`, `documents_catalog.csv`, `benchmark_selection.csv`
- `ground_truth/` (empty folder for human-verified transcriptions) & `benchmark_outputs/`

## 4. Locating & Opening One Specific PDF On Demand

```powershell
python -c "import os, sqlite3, pathlib
root = pathlib.Path(os.environ['EUREKA_NEWSPAPER_DATASET_ROOT'])
conn = sqlite3.connect(pathlib.Path(os.environ.get('EUREKA_DATASET_CATALOG_DIR', pathlib.Path(os.environ['LOCALAPPDATA'])/'EUREKA_DATASET_CATALOG'))/'dataset_catalog.sqlite')
for row in conn.execute(\"SELECT doc_id, candidate_publication, candidate_regional_edition, page_count, relative_path FROM documents WHERE candidate_publication='loksatta' AND inventory_status != 'REMOVED' LIMIT 10\"):
    print(row[0], row[1], row[2], row[3], root / row[4])"
```
