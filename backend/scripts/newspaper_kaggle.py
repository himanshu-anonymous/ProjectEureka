"""Local pilot only. Import archived OCR or prepare a private Kaggle batch, without inference."""
import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata
import uuid
from zipfile import ZipFile, ZIP_DEFLATED

from newspaper_local import configure, ISSUES, pilot_root

RESULT_SHA = "a2f2879a875dfbb2c8ca126bb9a5d96ac24a8a76ca5822be2699bc421d2b61bc"
BUNDLE_SHA = "448fd979911b325902abb072cb7bd0ef343191d1546359a4940bda4607d6a2c6"
DAY = date(2026, 12, 13)
REGION = "mumbai-city"
EXPECTED = {("lokmat", n) for n in range(1, 13)} | {("loksatta", 10), ("maharashtratimes", 15)}
NATIVE = ("maharashtratimes", 2)
REMAINING = {(code, n) for code, (_, _, size) in ISSUES.items()
             for n in range(1, size + 1)} - EXPECTED - {NATIVE}


def output_directory():
    return pilot_root() / "kaggle45"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def checked_zip(name, expected):
    from io import BytesIO
    archive = pilot_root().parent / "EUREKA_DATASET_CATALOG/phase4d2_gpu_verify"
    data = (archive / name).read_bytes()
    require(digest(data) == expected, f"Unexpected archive checksum for {name}")
    return ZipFile(BytesIO(data))


def read_results():
    results = {}
    with checked_zip("phase4d2_complete_issue_results.zip", RESULT_SHA) as z:
        summary = json.loads(z.read("phase4d2_summary.json"))
        require(summary["runtime"]["active_device"] == "gpu:0", "Unexpected runtime")
        for row in summary["stage_b_pages"] + summary["stage_c_lokmat_pages"]:
            code, = [k for k, (_, filename, _) in ISSUES.items() if filename == row["source_pdf"]]
            n = row["page_number"]
            key = code, n
            require(key in EXPECTED and key not in results, f"Unexpected or duplicate page {key}")
            folder = {"lokmat": "lokmat_marathi", "maharashtratimes": "maharashtra_times"}.get(code, code)
            prefix = f"evidence/{folder}/2026/12/13/{REGION}/page_{n:04d}_attempt_1_"
            evidence, = [name for name in z.namelist() if name.startswith(prefix)]
            ev = json.loads(z.read(evidence))
            text = z.read("raw_text/" + row["label"] + ".txt").decode("utf8")
            require(row["status"] == "COMPLETED" and row["evidence_sha256_verified"]
                    and ev["page_number"] == n and ev["lang"] == "mr"
                    and row["engine_name"] == ev["engine_name"] == "paddleocr_gpu"
                    and row["engine_version"] == ev["engine_version"]
                    and 0 <= row["confidence"] <= 1
                    and text == ev["column_aware_text"] and len(text) == row["char_count"]
                    and unicodedata.is_normalized("NFC", text) and re.search("[\u0900-\u097f]", text),
                    f"Invalid OCR or evidence for {key}")
            results[key] = row, text
    require(results.keys() == EXPECTED, "Incomplete import")
    return results


def read_batch(path, expected_sha, *, input_archive=None, expected_pages=None):
    """Read the downloaded archive in memory. Never extract or execute its contents."""
    from io import BytesIO
    require(path.stat().st_size <= 128 * 1024**2, "Unexpected result file size")
    data = path.read_bytes()
    require(digest(data) == expected_sha, "Result hash differs from the Kaggle log")
    with ZipFile(input_archive or output_directory() / "eureka45_input.zip") as src:
        raw = src.read("eureka45.json")
    batch = json.loads(raw)
    if expected_pages is None:
        expected_pages = REMAINING
        require(batch["schema"] == "eureka-kaggle-45-v1" and batch["publish_date"] == DAY.isoformat()
                and batch["edition_code"] == REGION, "Wrong source manifest")
    else:
        require(batch["schema"] == "eureka-kaggle-edition-v2"
                and batch["page_count"] == len(expected_pages) and len(batch["issues"]) == 1,
                "Wrong edition manifest")
    mapping = {(item["publication"], page): (index, item["source_sha256"])
               for item in batch["issues"] for index, page in enumerate(item["physical_pages"], 1)}
    image_hashes = {(item["publication"], int(page)): batch["files"][filename]
                    for item in batch["issues"] for page, filename in item.get("images", {}).items()}
    require(mapping.keys() == expected_pages, "Wrong physical page selection")
    results = {}
    with ZipFile(BytesIO(data)) as z:
        names = {"eureka45.json", "results.json"} | {
            f"{code}_p{n:03d}{suffix}" for code, n in expected_pages for suffix in (".txt", ".evidence.json")
        }
        require(len(z.infolist()) == len(names) and set(z.namelist()) == names
                and all(i.file_size < 32 * 1024**2 for i in z.infolist())
                and sum(i.file_size for i in z.infolist()) < 512 * 1024**2, "Invalid result contents")
        require(z.read("eureka45.json") == raw, "Results for a different input package")
        for row in json.loads(z.read("results.json")):
            code, n = row["publication"], row["page_number"]
            key = code, n
            label = f"{code}_p{n:03d}"
            require(type(n) is int and key in mapping and key not in results and row["label"] == label
                    and row["manifest_sha256"] == digest(raw)
                    and mapping[key] == (row["subset_page"], row["source_sha256"]), f"Bad mapping {key}")
            if key in image_hashes:
                require(row["rendered_sha256"] == image_hashes[key], f"Wrong image checksum {key}")
            txt, proof = z.read(label + ".txt"), z.read(label + ".evidence.json")
            require(digest(txt) == row["text_sha256"] and digest(proof) == row["evidence_sha256"],
                    f"Payload mismatch {key}")
            text, ev = txt.decode("utf8"), json.loads(proof)
            edition_id = uuid.uuid5(uuid.NAMESPACE_URL, row["source_sha256"])
            require(ev["edition_id"] == str(edition_id)
                    and ev["page_id"] == str(uuid.uuid5(edition_id, str(n)))
                    and ev["page_number"] == n and ev["lang"] == "mr"
                    and ev["runtime"]["compiled_with_cuda"] is True
                    and ev["runtime"]["active_device"] == "gpu:0"
                    and ev["effective_max_candidates"] == 10000
                    and ev["engine_name"] == row["engine_name"] == "paddleocr_gpu"
                    and ev["engine_version"] == row["engine_version"]
                    and (row["confidence"] is None or 0 <= row["confidence"] <= 1)
                    and text == ev["column_aware_text"] and len(text) == row["char_count"]
                    and text.strip() and "\x00" not in text and unicodedata.is_normalized("NFC", text),
                    f"Bad OCR provenance or text {key}")
            results[key] = row, text
    require(results.keys() == expected_pages, "Incomplete batch")
    print("Pages with Devanagari:", sum(bool(re.search("[\u0900-\u097f]", t)) for _, t in results.values()))
    return results


def inventory(db):
    from sqlalchemy import select, text
    from eureka.newspaper.models import NewspaperEdition, NewspaperPublication, NewspaperPage
    require(db.scalar(text("select current_database()")) == "eureka_newspaper_5e", "Wrong database")
    assets = (pilot_root() / "assets").resolve()
    pages = {}
    for code, (_, _, size) in ISSUES.items():
        edition = db.scalars(select(NewspaperEdition).join(NewspaperPublication)
                             .where(NewspaperPublication.code == code, NewspaperEdition.publish_date == DAY,
                                    NewspaperEdition.edition_code == REGION)).one()
        source = (assets / edition.original_asset_key).resolve()
        require(source.is_relative_to(assets)
                and digest(source.read_bytes()) == edition.original_sha256, "Source mismatch")
        rows = db.scalars(select(NewspaperPage).where(NewspaperPage.edition_id == edition.id)
                          .order_by(NewspaperPage.page_number).with_for_update(nowait=True)).all()
        require([p.page_number for p in rows] == list(range(1, size + 1)), "Unexpected page inventory")
        for page in rows:
            pages[code, page.page_number] = edition, page, source
    return pages


def import_verified(db, pages, results, apply, *, remote=False):
    from eureka.newspaper.enums import NewspaperExtractionMethod
    from eureka.newspaper.ocr.base import OCRPageResult
    from eureka.newspaper.processing import NewspaperPageProcessor, rerun_failed_page
    processor = NewspaperPageProcessor()
    pending = []
    for key, (row, text) in results.items():
        edition, page, _ = pages[key]
        require(edition.original_sha256 == row["source_sha256"] and page.rendered_image_key,
                f"Edition mismatch or missing image {key}")
        if page.status == "COMPLETED":
            require(page.ocr_text == text and page.extraction_method == "OCR"
                    and page.ocr_engine == row["engine_name"] and page.ocr_model_version == row["engine_version"]
                    and page.confidence == row["confidence"], f"Conflicting result {key}")
            continue
        expected_status = "REMOTE_PENDING" if remote else "FAILED"
        expected_error = "OCR_REMOTE_PENDING" if remote else "OCR_UNAVAILABLE"
        require(page.status == expected_status and not page.ocr_text and expected_error in (page.last_error or ""),
                f"Refusing to replace {key}")
        pending.append(key)
    print(f"Verified {len(results)} results, {len(pending)} pending, {sum(len(t) for _, t in results.values())} characters")
    if not apply:
        return
    for key in pending:
        edition, page, _ = pages[key]
        row, text = results[key]
        job = rerun_failed_page(db, page.id, reset_attempts=False)
        worker_id = "kaggle-remote-import" if remote else ("kaggle-45-import" if key in REMAINING else "kaggle-4d2-import")
        _, token, skipped = processor.claim_page(db, page_id=page.id, job_id=job.id, worker_id=worker_id)
        require(token and not skipped, f"Claim failed {key}")
        result = OCRPageResult(engine_name=row["engine_name"], engine_version=row["engine_version"],
                               extraction_method=NewspaperExtractionMethod.OCR, extracted_text=text,
                               confidence=row["confidence"])
        outcome = processor.persist_success(db, page_id=page.id, edition_id=edition.id,
                                            claim_token=token, result=result, job_id=job.id)
        require(outcome.outcome == "completed", f"Failed to persist {key}")


def make_notebook(batch_hash, zip_hash, page_count=45):
    intro = f"""# EUREKA • {page_count} physical pages • private GPU run

Attach eureka45_input.zip as a private Kaggle dataset. Keep notebook and outputs private.
Use a fresh T4 GPU session with internet for dependencies and model downloads.
This uses the previous CUDA 13.0 wheel and the Phase 4D.2 adapter. It stops without GPU support.
Run the final cell again in the same session to resume verified checkpoints.
Download eureka45_results.zip and retain its printed SHA-256. Do not publish the dataset or outputs."""
    setup = """import os, subprocess, sys
from pathlib import Path
if not Path('/kaggle/working').is_dir() or sys.platform != 'linux':
    raise RuntimeError('Kaggle GPU only')
subprocess.run(['nvidia-smi', '-L'], check=True)
pip = [sys.executable, '-m', 'pip', 'install', '-q']
subprocess.run(pip + ['paddlepaddle-gpu==3.3.1', '-i',
                      'https://www.paddlepaddle.org.cn/packages/stable/cu130/'], check=True)
subprocess.run(pip + ['paddleocr==3.4.1','paddlex==3.4.3','pypdfium2==5.15.2',
                      'opencv-contrib-python==4.10.0.84','pillow>=10,<14'], check=True)"""
    launch = f"""import hashlib, json, tempfile, zipfile
def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
inputs = Path('/kaggle/input')
expected = '{batch_hash}'
matches = [p for p in inputs.rglob('eureka45.json') if checksum(p) == expected]
if matches:
    root = matches[0].parent
else:
    archive, = [p for p in inputs.rglob('eureka45_input.zip') if checksum(p) == '{zip_hash}']
    root = Path(tempfile.mkdtemp())
    with zipfile.ZipFile(archive) as z:
        z.extractall(root)
manifest = root / 'eureka45.json'
if checksum(manifest) != expected:
    raise ValueError('Wrong manifest')
for name, sha in json.loads(manifest.read_bytes())['files'].items():
    if checksum(root / name) != sha:
        raise ValueError(name)
subprocess.run([sys.executable, '-I', str(root / 'run_gpu.py'), expected], check=True)"""
    cells = [dict(cell_type="markdown", metadata={}, source=intro.splitlines(True))]
    for block in [setup, launch]:
        compile(block, "notebook", "exec")
        cells.append(dict(cell_type="code", metadata={}, execution_count=None, outputs=[],
                          source=block.splitlines(True)))
    return dict(nbformat=4, nbformat_minor=4, cells=cells,
                metadata=dict(kernelspec=dict(display_name="Python 3", language="python", name="python3")))


def build_package(sources, *, selections=None, output=None, publish_date=DAY, edition_code=REGION):
    from contextlib import closing
    from io import BytesIO
    import pypdfium2 as pdfium

    if output is None:
        output = output_directory()
    files = gpu_bundle_files()
    issues = []
    if selections is None:
        selections = {code: (ISSUES[code][2], sorted(n for pub, n in REMAINING if pub == code))
                      for code in sources}
        schema = "eureka-kaggle-45-v1"
    else:
        schema = "eureka-kaggle-edition-v2"
        require(len(sources) == 1 and sources.keys() == selections.keys(), "Expected one edition")
    for code, path in sorted(sources.items()):
        size, numbers = selections[code]
        require(numbers and len(numbers) == len(set(numbers))
                and all(type(n) is int and 1 <= n <= size for n in numbers),
                "Invalid physical page selection")
        data = path.read_bytes()
        filename = code + "_partial.pdf"
        stream = BytesIO()
        with pdfium.PdfDocument(data) as original, pdfium.PdfDocument.new() as subset:
            require(len(original) == size, "Source page count changed")
            subset.import_pages(original, pages=[n - 1 for n in numbers])
            subset.save(stream)
            files[filename] = stream.getvalue()
            with pdfium.PdfDocument(files[filename]) as check:
                require(len(check) == len(numbers), "Subset length mismatch")
                for i, n in enumerate(numbers):
                    with closing(original[n - 1]) as a, closing(check[i]) as b:
                        require(a.get_size() == b.get_size(), "Subset dimensions mismatch")
                        with closing(a.render(scale=0.25)) as x, closing(b.render(scale=0.25)) as y:
                            require(bytes(x.buffer) == bytes(y.buffer), f"Subset mismatch {code} {n}")
        issues.append(dict(publication=code, source_sha256=digest(data),
                           file=filename, physical_pages=numbers))
        print(code, len(numbers), "pages verified")

    write_package(files, issues, schema, output, publish_date, edition_code)


def gpu_bundle_files():
    with checked_zip("phase4d2_complete_issue_bundle.zip", BUNDLE_SHA) as bundle:
        files = {name: bundle.read(name) for name in bundle.namelist()
                 if name.startswith("src/") and name.endswith(".py")}
    files["run_gpu.py"] = Path(__file__).with_name("newspaper_kaggle_gpu.py").read_bytes()
    for name, payload in files.items():
        compile(payload, name, "exec")
    return files


def build_image_package(code, source_sha256, images, *, output, publish_date, edition_code):
    """ZIP editions already hold validated page images; send their exact original bytes."""
    files = gpu_bundle_files()
    image_names = {}
    for number, (extension, data) in sorted(images.items()):
        require(type(number) is int and number >= 1 and extension in {".png", ".jpg", ".jpeg", ".tiff"},
                "Unsupported page image")
        name = f"page_{number:04d}{extension}"
        files[name] = data
        image_names[str(number)] = name
    require(image_names, "Empty image batch")
    issue = dict(publication=code, source_sha256=source_sha256,
                 physical_pages=sorted(images), images=image_names)
    write_package(files, [issue], "eureka-kaggle-edition-v2", output, publish_date, edition_code)


def write_package(files, issues, schema, output, publish_date, edition_code):
    count = sum(len(item["physical_pages"]) for item in issues)
    manifest = dict(schema=schema, publish_date=publish_date.isoformat(), edition_code=edition_code,
                    issues=issues, files={name: digest(data) for name, data in files.items()})
    if schema == "eureka-kaggle-edition-v2":
        manifest["page_count"] = count
    files["eureka45.json"] = json.dumps(manifest, indent=2).encode()
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "eureka45_input.zip"
    with ZipFile(archive.with_suffix(".part"), "w", ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    with ZipFile(archive.with_suffix(".part")) as z:
        require(set(z.namelist()) == set(files) and all(z.read(k) == v for k, v in files.items()),
                "Package verification failed")
    archive.with_suffix(".part").replace(archive)
    notebook = make_notebook(digest(files["eureka45.json"]), digest(archive.read_bytes()), count)
    (output / "eureka45.ipynb").write_text(json.dumps(notebook, indent=2), encoding="utf8")
    print(archive, archive.stat().st_size, digest(archive.read_bytes()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "import", "package", "check45", "import45"])
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--sha256", help="Result hash printed by the private Kaggle job")
    args = parser.parse_args()
    action = args.action
    batch = None
    if action.endswith("45"):
        archive = args.archive or output_directory() / "eureka45_results.zip"
        batch = read_batch(archive.resolve(), args.sha256)
    configure()
    from eureka.core.database import sync_db_context
    results = read_results()
    with sync_db_context() as db:
        pages = inventory(db)
        import_verified(db, pages, results, action == "import")
        if batch:
            require(all(pages[k][1].status == "COMPLETED" for k in EXPECTED)
                    and pages[NATIVE][1].extraction_method == "PDF_TEXT"
                    and pages[NATIVE][1].ocr_text, "Missing prior results")
            import_verified(db, pages, batch, action == "import45")
        if action == "package":
            require(all(pages[k][1].status == "COMPLETED" for k in EXPECTED)
                    and pages[NATIVE][1].extraction_method == "PDF_TEXT", "Existing results missing")
            require({k for k, (_, p, _) in pages.items() if p.status == "FAILED"
                     and not p.ocr_text and "OCR_UNAVAILABLE" in (p.last_error or "")} == REMAINING,
                    "Unexpected outstanding pages")
            sources = {code: pages[code, 1][2] for code, _ in REMAINING}
    if action == "package":
        build_package(sources)
    print(action, "complete")


if __name__ == "__main__":
    main()
