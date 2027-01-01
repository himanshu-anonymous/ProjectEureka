"""Read-only single-page OCR benchmark; emits stage timings without storing newspaper text."""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import time
import uuid

from eureka.newspaper.ocr.base import PageProcessingRequest
from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUConfig, PaddleOCRGPUEngine
from eureka.newspaper.pdf_text import NativePDFTextExtractor
from eureka.newspaper.rendering import PDFRenderConfig, PyPDFium2RenderBackend


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--page", required=True, type=int)
    parser.add_argument("--tile-batch", type=int, default=1, choices=range(1, 9))
    parser.add_argument("--recognition-batch", type=int, default=0, choices=range(0, 33))
    args = parser.parse_args()
    start = time.perf_counter()
    payload = args.pdf.read_bytes()
    if hashlib.sha256(payload).hexdigest() != args.sha256:
        raise RuntimeError("Benchmark PDF does not match the expected checksum")
    bitmap = PyPDFium2RenderBackend().render_page(payload, args.page, PDFRenderConfig())
    render_seconds = time.perf_counter() - start
    print(json.dumps({"stage": "render", "seconds": render_seconds, "width": bitmap.width_px,
                      "height": bitmap.height_px}), flush=True)
    start = time.perf_counter()
    native, decision, _ = NativePDFTextExtractor().extract_and_evaluate(payload, page_number=args.page, language="mr")
    native_seconds = time.perf_counter() - start
    print(json.dumps({"stage": "native_gate", "seconds": native_seconds, "usable": decision.usable}), flush=True)
    if native is not None:
        raise RuntimeError("Choose a benchmark page requiring real OCR")
    del payload
    request = PageProcessingRequest(edition_id=uuid.uuid4(), page_id=uuid.uuid4(), page_number=args.page,
        publication_code="benchmark", edition_code="read-only", publish_date=date.today(),
        original_asset_key="originals/benchmark/source.pdf", original_sha256=args.sha256,
        rendered_image_key="pages/benchmark/page.png", rendered_image_sha256=hashlib.sha256(bitmap.png_bytes).hexdigest())
    engine = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(tile_batch_size=args.tile_batch,
        recognition_batch_size=args.recognition_batch, save_extraction_evidence=False),
        payload_loader=lambda _: (bitmap.png_bytes, "image/png"))
    start = time.perf_counter()
    runtime, _ = engine.ensure_initialized()
    cold_seconds = time.perf_counter() - start
    print(json.dumps({"stage": "model_initialization", "seconds": cold_seconds,
                      "device": runtime.active_device}), flush=True)
    start = time.perf_counter()
    inference = engine.infer_page(request)
    inference_seconds = time.perf_counter() - start
    print(json.dumps({"stage": "gpu_inference", "seconds": inference_seconds,
                      "tiles": len(inference.tile_records)}), flush=True)
    start = time.perf_counter()
    result = engine.reconstruct_page(request, inference)
    reconstruction_seconds = time.perf_counter() - start
    if not result.extracted_text.strip():
        raise RuntimeError("Benchmark returned empty OCR text")
    print(json.dumps({"stage": "result", "render_seconds": render_seconds,
                      "native_gate_seconds": native_seconds, "model_initialization_seconds": cold_seconds,
                      "inference_seconds": inference_seconds, "reconstruction_seconds": reconstruction_seconds,
                      "characters": len(result.extracted_text), "text_sha256": hashlib.sha256(result.extracted_text.encode()).hexdigest(),
                      "text_md5": hashlib.md5(result.extracted_text.encode()).hexdigest(),
                      "confidence": result.confidence}), flush=True)


if __name__ == "__main__":
    main()
