"""Kaggle-only GPU entry point. Run through the generated notebook."""
from dataclasses import replace
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid
from zipfile import ZipFile, ZIP_DEFLATED


def digest(data):
    return sha256(data).hexdigest()


def batch_jobs(batch):
    """Validate the manifest before initializing any GPU resources."""
    schema = batch["schema"]
    if schema not in ("eureka-kaggle-45-v1", "eureka-kaggle-edition-v2"):
        raise ValueError("Unsupported OCR batch schema")
    jobs = []
    identities = set()
    for item in batch["issues"]:
        for index, physical in enumerate(item["physical_pages"], 1):
            identity = (item["publication"], physical)
            if type(physical) is not int or physical < 1 or identity in identities:
                raise ValueError("Invalid or duplicate physical page")
            identities.add(identity)
            jobs.append((item, index, physical))
    if schema == "eureka-kaggle-45-v1":
        expected = 45
    else:
        if len(batch["issues"]) != 1:
            raise ValueError("Edition batch requires exactly one source")
        expected = batch["page_count"]
        if type(expected) is not int or expected < 1:
            raise ValueError("Invalid page count")
    if len(jobs) != expected:
        raise ValueError("Physical page count does not match manifest")
    return jobs


def run(root, manifest_hash):
    if not Path("/kaggle/working").is_dir() or sys.platform != "linux":
        raise RuntimeError("Run only in a private Kaggle GPU notebook.")
    raw = (root / "eureka45.json").read_bytes()
    if digest(raw) != manifest_hash:
        raise ValueError("Wrong manifest")
    batch = json.loads(raw)
    jobs = batch_jobs(batch)
    for name, expected in batch["files"].items():
        if digest((root / name).read_bytes()) != expected:
            raise ValueError(f"Wrong input hash for {name}")

    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    sys.path.insert(0, str(root / "src"))
    from eureka.core.config import Settings
    from eureka.newspaper.ocr.base import PageProcessingRequest
    from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
    from eureka.newspaper.rendering import NewspaperPageRenderer, PDFRenderConfig, PyPDFium2RenderBackend
    from eureka.newspaper.storage import LocalNewspaperStorage, build_original_asset_key, build_page_image_key
    import paddle
    if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count() < 1:
        raise RuntimeError("CUDA GPU required. CPU fallback disabled.")
    paddle.set_device("gpu:0")
    day = date.fromisoformat(batch["publish_date"])
    region = batch["edition_code"]
    output = Path("/kaggle/working") / ("eureka45-" + manifest_hash[:12])
    output.mkdir(exist_ok=True)
    with TemporaryDirectory() as scratch:
        settings = Settings(NEWSPAPER_STORAGE_ROOT=scratch)
        storage = LocalNewspaperStorage(Path(scratch), settings=settings)
        renderer = NewspaperPageRenderer(backend=PyPDFium2RenderBackend(),
                                         config=PDFRenderConfig.from_settings(settings))
        engine = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(device="gpu:0"),
                                    storage=storage, settings=settings)
        runtime, _ = engine.ensure_initialized()
        if runtime.active_device != "gpu:0":
            raise RuntimeError("Unexpected Paddle device")
        keys = {}
        for item in batch["issues"]:
            code = item["publication"]
            if "images" in item:
                continue
            checksum = batch["files"][item["file"]]
            keys[code] = build_original_asset_key(publication_code=code, publish_date=day,
                                                  edition_code=region, sha256_hex=checksum, extension=".pdf")
            storage.store_bytes(keys[code], (root / item["file"]).read_bytes(),
                                expected_sha256=checksum, content_type="application/pdf")

        rows = []
        for item, index, physical in jobs:
            code = item["publication"]
            label = f"{code}_p{physical:03d}"
            meta = output / (label + ".record.json")
            txt = output / (label + ".txt")
            ev = output / (label + ".evidence.json")
            identity = dict(publication=code, page_number=physical, subset_page=index,
                            source_sha256=item["source_sha256"], manifest_sha256=manifest_hash)
            if meta.exists() and txt.exists() and ev.exists():
                saved = json.loads(meta.read_bytes())
                if (all(saved.get(k) == v for k, v in identity.items())
                        and digest(txt.read_bytes()) == saved["text_sha256"]
                        and digest(ev.read_bytes()) == saved["evidence_sha256"]):
                    rows.append(saved)
                    continue
            edition_id = uuid.uuid5(uuid.NAMESPACE_URL, item["source_sha256"])
            image_name = item.get("images", {}).get(str(physical))
            if image_name:
                image_digest = batch["files"][image_name]
                image_key = build_page_image_key(publication_code=code, publish_date=day,
                    edition_code=region, page_number=physical, extension=Path(image_name).suffix)
                storage.store_bytes(image_key, (root / image_name).read_bytes(), expected_sha256=image_digest)
                original_key = image_key
                original_digest = item["source_sha256"]
            else:
                original_key = keys[code]
                original_digest = batch["files"][item["file"]]
            request = PageProcessingRequest(
                edition_id=edition_id, page_id=uuid.uuid5(edition_id, str(physical)),
                publication_code=code, edition_code=region, publish_date=day,
                page_number=index, original_asset_key=original_key,
                original_sha256=original_digest, language="mr",
            )
            if image_name:
                rendered = replace(request, rendered_image_key=image_key, rendered_image_sha256=image_digest)
                rendered_sha, effective_dpi = image_digest, None
            else:
                rendered, asset = renderer.ensure_page_rendered(storage, request)
                rendered_sha, effective_dpi = asset.sha256, asset.effective_dpi
            # OCR evidence always uses the page number in the registered edition.
            result = engine.process_page(replace(rendered, page_number=physical))
            evidence = (Path(scratch) / result.diagnostics["evidence_relpath"]).read_bytes()
            text = result.extracted_text.encode("utf8")
            proof = json.loads(evidence)
            if (not text.strip() or digest(evidence) != result.diagnostics["evidence_sha256"]
                    or proof["page_number"] != physical or proof["column_aware_text"] != result.extracted_text):
                raise ValueError(f"Invalid OCR result for {label}")
            record = dict(**identity, label=label, text_sha256=digest(text), evidence_sha256=digest(evidence),
                          rendered_sha256=rendered_sha, effective_dpi=effective_dpi,
                          engine_name=result.engine_name, engine_version=result.engine_version,
                          confidence=result.confidence, char_count=len(result.extracted_text))
            txt.write_bytes(text)
            ev.write_bytes(evidence)
            meta.write_text(json.dumps(record), encoding="utf8")
            rows.append(record)
            print(f"{len(rows)}/{len(jobs)} {label} verified", flush=True)

    archive = output.parent / "eureka45_results.zip"
    with ZipFile(archive.with_suffix(".part"), "w", ZIP_DEFLATED) as out:
        out.writestr("eureka45.json", raw)
        out.writestr("results.json", json.dumps(rows, indent=2))
        for row in rows:
            for ext in (".txt", ".evidence.json"):
                filename = row["label"] + ext
                out.write(output / filename, filename)
    archive.with_suffix(".part").replace(archive)
    print(archive, digest(archive.read_bytes()))


if __name__ == "__main__":
    run(Path(__file__).resolve().parent, sys.argv[1])
