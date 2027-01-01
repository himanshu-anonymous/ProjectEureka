"""Phase 4D verification suite for provisional PaddleOCR GPU adapter & layout/tiling logic.

Covers:
- Lazy import isolation (no paddle/paddleocr/paddlex/PIL/numpy/cv2 loaded at import time)
- BaseOCREngine contract, DB column bounds (ocr_engine <= 64, ocr_model_version <= 128), config/settings mapping
- Strict GPU runtime validation and CPU-fallback prohibition
- Init-time DBPostProcess.max_candidates mutation, readback verification, and failure guards
- Bounded overlapping tiling math, max_tiles guard, coordinate restoration, and Phase 4C.7/4C.8 seam suppression
- Multi-column XY-cut + gutter-peel reconstruction preserving raw, 1-column, and column-aware outputs separately
- Mocked single-pass and tiled E2E extraction with LocalNewspaperStorage, NFC normalization, private JSON evidence,
  and zero full-OCR-text logging
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import sys
import types
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import numpy as np
import pytest

from eureka.core.config import Settings, get_settings
from eureka.newspaper.enums import NewspaperExtractionMethod
from eureka.newspaper.ocr.base import (
    BaseOCREngine,
    NonRetryableOCRError,
    PageProcessingRequest,
    RetryableOCRError,
)
from eureka.newspaper.ocr.layout import (
    DetectedOCRRegion,
    compute_overlapping_tiles,
    extract_regions_from_paddle_payload,
    reconstruct_column_aware_text,
    stitch_tiled_regions,
)
from eureka.newspaper.ocr.paddle_gpu import (
    DEVANAGARI_SHARED_MODEL_NOTE,
    PaddleOCRGPUConfig,
    PaddleOCRGPUEngine,
    PaddleRuntimeInfo,
    map_paddle_runtime_error,
)
from eureka.newspaper.storage import LocalNewspaperStorage, build_page_image_key, compute_sha256_bytes


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_request(
    *,
    page_number: int = 1,
    rendered_image_key: str | None = "pages/loksatta/2026/12/13/mumbai/page_0001_abc.png",
    rendered_image_sha256: str | None = None,
    language: str = "mr",
) -> PageProcessingRequest:
    return PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_number=page_number,
        publication_code="loksatta",
        edition_code="mumbai",
        publish_date=date(2026, 12, 13),
        original_asset_key="originals/loksatta/2026/12/13/mumbai/source_abc.pdf",
        original_sha256="a" * 64,
        rendered_image_key=rendered_image_key,
        rendered_image_sha256=rendered_image_sha256,
        attempt_number=1,
        language=language,
    )


def _ok_runtime_probe(_cfg: PaddleOCRGPUConfig) -> PaddleRuntimeInfo:
    return PaddleRuntimeInfo(
        paddle_version="3.3.1",
        paddleocr_version="3.4.1",
        paddlex_version="3.4.3",
        compiled_with_cuda=True,
        gpu_count=2,
        active_device="gpu:0",
    )


class _FakeImage:
    """Lightweight RGB image stub supporting .size and .crop() + numpy conversion."""

    def __init__(self, width: int, height: int, fill_rgb: Tuple[int, int, int] = (240, 220, 200)) -> None:
        self.size = (width, height)
        self._fill_rgb = fill_rgb
        self.crops_requested: List[Tuple[int, int, int, int]] = []

    def crop(self, box: Tuple[int, int, int, int]) -> "_FakeImage":
        tx1, ty1, tx2, ty2 = box
        self.crops_requested.append((tx1, ty1, tx2, ty2))
        return _FakeImage(tx2 - tx1, ty2 - ty1, fill_rgb=self._fill_rgb)

    def __array__(self, dtype: Any = None) -> np.ndarray:
        # Keep allocation tiny for huge synthetic broadsheets when only dimensions/crop coords are asserted,
        # while preserving real 3-channel uint8 BGR/RGB channel verification for small images.
        w, h = self.size
        if w * h <= 4_000_000:
            arr = np.empty((h, w, 3), dtype=np.uint8)
            arr[:, :] = self._fill_rgb
        else:
            arr = np.empty((64, 64, 3), dtype=np.uint8)
            arr[:, :] = self._fill_rgb
        return arr.astype(dtype) if dtype is not None else arr


def _make_fake_pipeline(
    predict_fn: Any,
    *,
    initial_max_candidates: int = 1000,
    det_model: str = "PP-OCRv5_mobile_det",
    rec_model: str = "devanagari_PP-OCRv5_mobile_rec",
) -> Any:
    post_op = SimpleNamespace(max_candidates=initial_max_candidates)
    text_det_model = SimpleNamespace(post_op=post_op, model_name=det_model)
    text_rec_model = SimpleNamespace(model_name=rec_model)
    paddlex_pipeline = SimpleNamespace(
        text_det_model=text_det_model,
        text_rec_model=text_rec_model,
        config={
            "SubPipelines": {
                "GeneralOCR": {
                    "SubModules": {
                        "TextDetection": {"model_name": det_model},
                        "TextRecognition": {"model_name": rec_model},
                    }
                }
            }
        },
    )
    return SimpleNamespace(paddlex_pipeline=paddlex_pipeline, predict=predict_fn)


# ---------------------------------------------------------------------------
# 1. Lazy Imports, Config Defaults, Engine Contract & DB Field Limits
# ---------------------------------------------------------------------------


def test_lazy_imports_do_not_load_ml_or_image_packages_in_clean_interpreter() -> None:
    backend_src = Path(__file__).resolve().parent.parent / "src"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(backend_src)
    code = (
        "import sys; "
        "import eureka.newspaper.ocr.layout; "
        "import eureka.newspaper.ocr.paddle_gpu; "
        "forbidden = ['paddle', 'paddleocr', 'paddlex', 'PIL', 'numpy', 'cv2']; "
        "loaded = [m for m in forbidden if m in sys.modules]; "
        "assert not loaded, f'Unexpected eager imports: {loaded}'; "
        "print('LAZY_IMPORT_OK')"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert "LAZY_IMPORT_OK" in proc.stdout


def test_engine_contract_settings_mapping_and_db_column_length_bounds() -> None:
    settings = Settings(
        NEWSPAPER_PADDLE_DEVICE="gpu:0",
        NEWSPAPER_PADDLE_LANG="mr",
        NEWSPAPER_PADDLE_DET_MODEL="PP-OCRv5_mobile_det",
        NEWSPAPER_PADDLE_REC_MODEL="devanagari_PP-OCRv5_mobile_rec",
        NEWSPAPER_PADDLE_MAX_CANDIDATES=10000,
        NEWSPAPER_PADDLE_TILING_ENABLED=True,
        NEWSPAPER_PADDLE_TILE_TRIGGER_MAX_SIDE_PX=4000,
        NEWSPAPER_PADDLE_TILE_MAX_WIDTH_PX=3520,
        NEWSPAPER_PADDLE_TILE_MAX_HEIGHT_PX=3520,
        NEWSPAPER_PADDLE_TILE_OVERLAP_PX=400,
        NEWSPAPER_PADDLE_MAX_TILES_PER_PAGE=16,
        NEWSPAPER_OCR_SAVE_EVIDENCE=True,
    )
    cfg = PaddleOCRGPUConfig.from_settings(settings)
    assert cfg.det_model_name == "PP-OCRv5_mobile_det"
    assert cfg.rec_model_name == "devanagari_PP-OCRv5_mobile_rec"
    assert cfg.lang == "mr"
    assert cfg.device == "gpu:0"
    assert cfg.max_candidates == 10000
    assert cfg.tile_overlap_x_px == 400 and cfg.tile_overlap_y_px == 400
    assert cfg.max_tiles_per_page == 16

    engine = PaddleOCRGPUEngine(config=cfg)
    assert isinstance(engine, BaseOCREngine)
    assert engine.engine_name == "paddleocr_gpu"
    assert len(engine.engine_name) <= 64
    assert engine.default_extraction_method == NewspaperExtractionMethod.OCR
    assert len(engine.engine_version) <= 128

    long_cfg = PaddleOCRGPUConfig(
        det_model_name="A" * 80,
        rec_model_name="B" * 80,
        lang="mr",
    )
    long_engine = PaddleOCRGPUEngine(
        config=long_cfg,
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(lambda _img: [], det_model="A" * 80, rec_model="B" * 80),
    )
    long_engine.ensure_initialized()
    assert len(long_engine.engine_version) <= 128


# ---------------------------------------------------------------------------
# 2. Strict GPU Guard, CPU Fallback Rejection & Version Compatibility
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("device", "probe", "expected_code"),
    [
        ("cpu", _ok_runtime_probe, "PADDLE_CPU_FALLBACK_FORBIDDEN"),
        ("CPU:0", _ok_runtime_probe, "PADDLE_CPU_FALLBACK_FORBIDDEN"),
        ("", _ok_runtime_probe, "PADDLE_CPU_FALLBACK_FORBIDDEN"),
        ("gpu:bad", _ok_runtime_probe, "PADDLE_INVALID_DEVICE"),
        (
            "gpu:0",
            lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "3.4.3", compiled_with_cuda=False, gpu_count=0, active_device="cpu"),
            "PADDLE_CUDA_UNAVAILABLE",
        ),
        (
            "gpu:0",
            lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "3.4.3", compiled_with_cuda=True, gpu_count=0, active_device="cpu"),
            "PADDLE_GPU_NOT_FOUND",
        ),
        (
            "gpu:2",
            lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "3.4.3", compiled_with_cuda=True, gpu_count=2, active_device="gpu:0"),
            "PADDLE_GPU_NOT_FOUND",
        ),
        (
            "gpu:0",
            lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "3.4.3", compiled_with_cuda=True, gpu_count=1, active_device="cpu"),
            "PADDLE_CPU_FALLBACK_FORBIDDEN",
        ),
        (
            "gpu:0",
            lambda _c: PaddleRuntimeInfo("2.6.2", "3.4.1", "3.4.3", compiled_with_cuda=True, gpu_count=1, active_device="gpu:0"),
            "PADDLE_VERSION_INCOMPATIBLE",
        ),
        (
            "gpu:0",
            lambda _c: PaddleRuntimeInfo("3.3.1", "2.8.1", "3.4.3", compiled_with_cuda=True, gpu_count=1, active_device="gpu:0"),
            "PADDLE_VERSION_INCOMPATIBLE",
        ),
        (
            "gpu:0",
            lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "2.9.0", compiled_with_cuda=True, gpu_count=1, active_device="gpu:0"),
            "PADDLE_VERSION_INCOMPATIBLE",
        ),
    ],
)
def test_gpu_guard_rejects_cpu_and_incompatible_runtimes(device: str, probe: Any, expected_code: str) -> None:
    engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(device=device),
        runtime_probe=probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(lambda _img: []),
    )
    with pytest.raises(NonRetryableOCRError) as exc:
        engine.process_page(_make_request())
    assert exc.value.error_code == expected_code


# ---------------------------------------------------------------------------
# 3. Init-time max_candidates Readback & PaddleX Internal Structure Guards
# ---------------------------------------------------------------------------


def test_init_time_max_candidates_mutation_and_readback_failures() -> None:
    # Success path mutates 1000 -> 10000 and records effective value
    fake_pipe = _make_fake_pipeline(lambda _img: [], initial_max_candidates=1000)
    engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(max_candidates=10000),
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: fake_pipe,
    )
    engine.ensure_initialized()
    assert fake_pipe.paddlex_pipeline.text_det_model.post_op.max_candidates == 10000
    assert engine._effective_max_candidates == 10000

    # Failure 1: missing paddlex_pipeline
    bad_no_px = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: SimpleNamespace(predict=lambda _img: []),
    )
    with pytest.raises(NonRetryableOCRError) as e1:
        bad_no_px.ensure_initialized()
    assert e1.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"

    # Failure 2: missing text_det_model or post_op
    bad_no_det = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: SimpleNamespace(paddlex_pipeline=SimpleNamespace(text_det_model=None)),
    )
    with pytest.raises(NonRetryableOCRError) as e2:
        bad_no_det.ensure_initialized()
    assert e2.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"

    bad_no_post = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: SimpleNamespace(
            paddlex_pipeline=SimpleNamespace(text_det_model=SimpleNamespace(post_op=None))
        ),
    )
    with pytest.raises(NonRetryableOCRError) as e3:
        bad_no_post.ensure_initialized()
    assert e3.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"

    # Failure 3: post_op missing max_candidates attribute
    bad_no_attr = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: SimpleNamespace(
            paddlex_pipeline=SimpleNamespace(text_det_model=SimpleNamespace(post_op=object()))
        ),
    )
    with pytest.raises(NonRetryableOCRError) as e4:
        bad_no_attr.ensure_initialized()
    assert e4.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"

    # Failure 4: unwritable max_candidates property
    class _ReadOnlyPostOp:
        @property
        def max_candidates(self) -> int:
            return 1000

    bad_readonly = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: SimpleNamespace(
            paddlex_pipeline=SimpleNamespace(text_det_model=SimpleNamespace(post_op=_ReadOnlyPostOp()))
        ),
    )
    with pytest.raises(NonRetryableOCRError) as e5:
        bad_readonly.ensure_initialized()
    assert e5.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"

    # Failure 5: silent ignore on write -> readback mismatch
    class _SilentIgnorePostOp:
        @property
        def max_candidates(self) -> int:
            return 1000

        @max_candidates.setter
        def max_candidates(self, _value: int) -> None:
            pass

    bad_readback = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: SimpleNamespace(
            paddlex_pipeline=SimpleNamespace(text_det_model=SimpleNamespace(post_op=_SilentIgnorePostOp()))
        ),
    )
    with pytest.raises(NonRetryableOCRError) as e6:
        bad_readback.ensure_initialized()
    assert e6.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"

    # Failure 6: resolved model mismatch
    bad_model = PaddleOCRGPUEngine(
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(lambda _img: [], rec_model="en_PP-OCRv5_mobile_rec"),
    )
    with pytest.raises(NonRetryableOCRError) as e7:
        bad_model.ensure_initialized()
    assert e7.value.error_code == "PADDLE_INTERNAL_CONFIG_INCOMPATIBLE"


# ---------------------------------------------------------------------------
# 4. Bounded Tiling Math, Payload Extraction, Seam Deduplication & Columns
# ---------------------------------------------------------------------------


def test_compute_overlapping_tiles_coverage_overlap_and_max_tiles_guard() -> None:
    # Within trigger threshold -> single full-page tile
    assert compute_overlapping_tiles(3957, 4000) == [(0, 0, 3957, 4000)]

    # Exceeds trigger -> balanced bounded tiles covering 100% with >= 400 px overlap
    tiles = compute_overlapping_tiles(6250, 10035)
    assert 1 < len(tiles) <= 16
    for tx1, ty1, tx2, ty2 in tiles:
        assert 0 <= tx1 < tx2 <= 6250
        assert 0 <= ty1 < ty2 <= 10035
        assert (tx2 - tx1) <= 3520
        assert (ty2 - ty1) <= 3520

    # Check adjacent overlap along X and Y rows
    xs = sorted({(tx1, tx2) for tx1, _, tx2, _ in tiles})
    ys = sorted({(ty1, ty2) for _, ty1, _, ty2 in tiles})
    assert xs[0][0] == 0 and xs[-1][1] == 6250
    assert ys[0][0] == 0 and ys[-1][1] == 10035
    for (_, prev_x2), (next_x1, _) in zip(xs, xs[1:]):
        assert prev_x2 - next_x1 >= 400
    for (_, prev_y2), (next_y1, _) in zip(ys, ys[1:]):
        assert prev_y2 - next_y1 >= 400

    # Max tiles guard
    with pytest.raises(NonRetryableOCRError) as exc_max:
        compute_overlapping_tiles(20000, 20000, max_tiles=16)
    assert exc_max.value.error_code == "PADDLE_MAX_TILES_EXCEEDED"

    # Invalid overlap >= tile size
    with pytest.raises(NonRetryableOCRError) as exc_ov:
        compute_overlapping_tiles(5000, 5000, max_tile_width_px=1000, overlap_x_px=1000)
    assert exc_ov.value.error_code == "INVALID_TILING_CONFIG"


def test_payload_extraction_seam_sliver_suppression_and_column_reconstruction() -> None:
    # v3 .json object, bare dict, v2 nested & flat formats + NFC normalization
    v3_obj = SimpleNamespace(
        json={"res": {"rec_texts": ["\u0958 e\u0301"], "rec_scores": [0.97], "rec_boxes": np.array([[10, 10, 80, 45]])}}
    )
    regs_v3 = extract_regions_from_paddle_payload([v3_obj])
    assert len(regs_v3) == 1
    assert regs_v3[0].text == "\u0915\u093c \u00e9"

    v2_nested = [[[[[15, 20], [115, 20], [115, 60], [15, 60]], ("मराठी", 0.95)]]]
    assert [r.text for r in extract_regions_from_paddle_payload(v2_nested)] == ["मराठी"]

    # Tile stitching: coordinate restoration, interior box preference, and row-seam clipped sliver suppression
    tile_outputs = [
        {
            "tile_id": "r0_c0",
            "crop_box_xyxy": (0, 0, 3264, 3520),
            "raw_structured_output": [
                {
                    "res": {
                        "rec_texts": ["टॅक्सी", "प्रकल्पाला", "जबाबदार", "धरणे", "योग्य", "ठरते"],
                        "rec_scores": [0.92, 0.91, 0.92, 0.99, 0.99, 0.97],
                        "rec_boxes": [
                            [894, 3212, 1031, 3290],
                            [1033, 3226, 1259, 3290],
                            [1270, 3234, 1477, 3286],
                            [1484, 3218, 1606, 3288],
                            [1602, 3209, 1729, 3298],
                            [895, 3295, 1050, 3373],
                        ],
                    }
                }
            ],
        },
        {
            "tile_id": "r1_c0",
            "crop_box_xyxy": (0, 3264, 3264, 6784),
            "raw_structured_output": [
                {
                    "res": {
                        # Top-edge clipped sliver spanning the 5 unclipped words + duplicate 'ठरते' + unique line
                        "rec_texts": ["चरसा्रयएपाराजजाजदार चरणचाँय", "ठरते", "नवीन ओळ"],
                        "rec_scores": [0.64, 0.96, 0.98],
                        "rec_boxes": [
                            [934, 0, 1720, 23],
                            [895, 31, 1050, 109],
                            [895, 300, 1150, 375],
                        ],
                    }
                }
            ],
        },
    ]
    stitched, summary = stitch_tiled_regions(tile_outputs, page_width_px=6250, page_height_px=6784)
    assert summary.tile_count == 2
    assert summary.raw_non_empty_regions == 9
    assert summary.deduplicated_regions == 7
    assert summary.removed_overlap_duplicates == 2
    assert summary.seam_clipped_suppressed == 1
    assert [r.text for r in stitched] == ["टॅक्सी", "प्रकल्पाला", "जबाबदार", "धरणे", "योग्य", "ठरते", "नवीन ओळ"]
    assert stitched[-1].y1 == 3264 + 300

    # Multi-column layout reconstruction preserves raw & 1-col baselines separately
    col_regions = [
        DetectedOCRRegion(0, "दैनिक", 1200, 20, 1900, 170, 0.99),
        DetectedOCRRegion(1, "मराठी", 1950, 25, 2800, 175, 0.99),
        DetectedOCRRegion(2, "महामुंबई", 120, 265, 850, 380, 0.99),
        DetectedOCRRegion(3, "मोठी बातमी", 880, 260, 1780, 385, 0.99),
        DetectedOCRRegion(4, "पहिली ओळ", 450, 405, 870, 470, 0.99),
        DetectedOCRRegion(5, "डावा भाग", 110, 420, 430, 475, 0.99),
        DetectedOCRRegion(6, "दुसरी ओळ", 110, 490, 870, 550, 0.99),
        DetectedOCRRegion(7, "तिसरी ओळ", 110, 1100, 870, 1160, 0.99),
        DetectedOCRRegion(8, "कॉलम दोन", 970, 405, 1770, 470, 0.99),
        DetectedOCRRegion(9, "पुढील मजकूर", 970, 490, 1770, 550, 0.99),
        DetectedOCRRegion(10, "शेवटची ओळ", 970, 1100, 1770, 1160, 0.99),
        DetectedOCRRegion(11, "महत्त्वाची टीप", 400, 720, 1500, 800, 0.99),
        DetectedOCRRegion(12, "तपशील माहिती", 400, 810, 1500, 870, 0.99),
        DetectedOCRRegion(13, "उजवा स्तंभ", 1920, 265, 2680, 340, 0.99),
        DetectedOCRRegion(14, "बातमी तीन", 1920, 360, 2680, 420, 0.99),
        DetectedOCRRegion(15, "सविस्तर वृत्त", 1920, 750, 2680, 810, 0.99),
        DetectedOCRRegion(16, "शेवट", 1920, 1100, 2680, 1160, 0.99),
    ]
    comp = reconstruct_column_aware_text(col_regions, page_width_px=2800.0)
    assert comp.raw_emission_text != comp.column_aware_text
    assert comp.single_column_text != comp.column_aware_text
    assert comp.zone_count >= 5
    assert comp.fallback_zone_count == 0
    assert comp.column_aware_text.index("महामुंबई मोठी बातमी") < comp.column_aware_text.index("डावा भाग पहिली ओळ")
    assert comp.column_aware_text.index("डावा भाग पहिली ओळ") < comp.column_aware_text.index("कॉलम दोन")
    assert comp.column_aware_text.index("कॉलम दोन") < comp.column_aware_text.index("उजवा स्तंभ")


# ---------------------------------------------------------------------------
# 5. Mocked E2E Engine Execution, Storage Integrity, Evidence & Error Mapping
# ---------------------------------------------------------------------------


def test_storage_validation_missing_and_corrupt_rendered_image(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "assets")
    engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(),
        storage=storage,
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(lambda _img: []),
    )

    # Missing rendered_image_key without payload_loader
    with pytest.raises(NonRetryableOCRError) as exc_missing_key:
        engine.process_page(_make_request(rendered_image_key=None))
    assert exc_missing_key.value.error_code == "MISSING_RENDERED_IMAGE"

    # Missing file on disk
    key = build_page_image_key(
        publication_code="loksatta",
        publish_date=date(2026, 12, 13),
        edition_code="mumbai",
        page_number=1,
    )
    with pytest.raises(NonRetryableOCRError) as exc_missing_file:
        engine.process_page(_make_request(rendered_image_key=key))
    assert exc_missing_file.value.error_code == "MISSING_RENDERED_IMAGE"

    # SHA-256 mismatch
    storage.store_bytes(key, b"fake-png-bytes")
    with pytest.raises(NonRetryableOCRError) as exc_corrupt:
        engine.process_page(_make_request(rendered_image_key=key, rendered_image_sha256="f" * 64))
    assert exc_corrupt.value.error_code == "CORRUPT_RENDERED_IMAGE"


def test_e2e_single_pass_with_mocked_pil_storage_evidence_and_no_text_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    storage = LocalNewspaperStorage(tmp_path / "storage")
    page_key = build_page_image_key(
        publication_code="lokmat",
        publish_date=date(2026, 12, 13),
        edition_code="mumbai",
        page_number=1,
    )
    raw_img_bytes = b"SYNTHETIC_PNG_BYTES_SINGLEPASS"
    stored = storage.store_bytes(page_key, raw_img_bytes)

    # Patch PIL.Image in sys.modules to test the lazy PIL decoding & RGB->BGR conversion path
    fake_rgb = _FakeImage(1200, 1800, fill_rgb=(10, 20, 30))

    class _FakeOpenedImage:
        def __enter__(self) -> "_FakeOpenedImage":
            return self

        def __exit__(self, *_args: Any) -> bool:
            return False

        def convert(self, mode: str) -> Any:
            return fake_rgb if mode == "RGB" else None

    fake_pil_image_mod = types.ModuleType("PIL.Image")
    fake_pil_image_mod.open = lambda _bio: _FakeOpenedImage()
    fake_pil_pkg = types.ModuleType("PIL")
    fake_pil_pkg.Image = fake_pil_image_mod
    monkeypatch.setitem(sys.modules, "PIL", fake_pil_pkg)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_pil_image_mod)

    observed_arrays: List[np.ndarray] = []

    def _fake_predict(img_arr: np.ndarray) -> List[Any]:
        observed_arrays.append(img_arr)
        # Verify BGR channel order (from RGB (10, 20, 30) -> BGR (30, 20, 10))
        assert img_arr.shape == (1800, 1200, 3)
        assert tuple(int(v) for v in img_arr[0, 0]) == (30, 20, 10)
        return [
            SimpleNamespace(
                json={
                    "res": {
                        "rec_texts": ["\u0958", "बातमी"],
                        "rec_scores": [0.94, 0.98],
                        "rec_boxes": [[100, 100, 200, 150], [220, 100, 380, 150]],
                    }
                }
            )
        ]

    engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(),
        storage=storage,
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(_fake_predict),
    )

    caplog.set_level(logging.DEBUG, logger="eureka.newspaper.ocr.paddle_gpu")
    req = _make_request(rendered_image_key=page_key, rendered_image_sha256=stored.sha256)
    res = engine.process_page(req)

    assert len(observed_arrays) == 1
    assert res.engine_name == "paddleocr_gpu"
    assert len(res.engine_version) <= 128
    assert res.extraction_method == NewspaperExtractionMethod.OCR
    assert res.extracted_text == "\u0915\u093c बातमी"  # NFC normalized + L->R grouped
    assert res.confidence == 0.96

    diag = res.diagnostics
    assert diag["effective_max_candidates"] == 10000
    assert diag["tiling_triggered"] is False
    assert diag["tile_count"] == 1
    assert diag["devanagari_shared_model_note"] == DEVANAGARI_SHARED_MODEL_NOTE
    assert len(diag["unresolved_limitations"]) >= 3
    assert diag["evidence_relpath"] and diag["evidence_relpath"].startswith("evidence/")
    assert diag["evidence_sha256"]

    evidence_path = storage.root_dir / diag["evidence_relpath"]
    assert evidence_path.is_file()
    evidence_bytes = evidence_path.read_bytes()
    assert compute_sha256_bytes(evidence_bytes) == diag["evidence_sha256"]
    evidence_json = json.loads(evidence_bytes.decode("utf-8"))
    for key in ("raw_regions", "raw_emission_text", "single_column_text", "column_aware_text", "zones", "tiles", "stitching_stats"):
        assert key in evidence_json

    # Full OCR text must never appear in logs
    all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "बातमी" not in all_logs
    assert "\u0915\u093c" not in all_logs


def test_e2e_tiled_broadsheet_and_custom_evidence_dir(tmp_path: Path) -> None:
    evidence_dir = tmp_path / "custom_evidence"
    broadsheet_img = _FakeImage(6250, 10035)
    calls: List[Tuple[int, int, int]] = []

    def _tiled_predict(tile_arr: np.ndarray) -> List[Any]:
        idx = len(calls)
        calls.append(tile_arr.shape)
        if idx == 0:
            return [{"res": {"rec_texts": ["स्तंभ एक"], "rec_scores": [0.95], "rec_boxes": [[100, 100, 420, 160]]}}]
        if idx == 1:
            # Right-column text inside tile 1 + duplicate near left overlap boundary
            return [
                {
                    "res": {
                        "rec_texts": ["स्तंभ दोन"],
                        "rec_scores": [0.97],
                        "rec_boxes": [[1500, 100, 1900, 160]],
                    }
                }
            ]
        return []

    engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(evidence_dir=evidence_dir),
        payload_loader=lambda _r: (b"synthetic-broadsheet", "image/png"),
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(_tiled_predict),
        image_decoder=lambda _b: broadsheet_img,
    )
    res = engine.process_page(_make_request(page_number=10))

    assert res.diagnostics["tiling_triggered"] is True
    assert res.diagnostics["tile_count"] == len(broadsheet_img.crops_requested)
    assert 1 < res.diagnostics["tile_count"] <= 16
    assert "स्तंभ एक" in res.extracted_text and "स्तंभ दोन" in res.extracted_text
    assert res.diagnostics["stitching_stats"]["tile_count"] == res.diagnostics["tile_count"]
    assert res.diagnostics["evidence_relpath"]
    assert (evidence_dir / res.diagnostics["evidence_relpath"]).is_file()


def test_runtime_error_mapping_retryable_vs_non_retryable() -> None:
    assert isinstance(map_paddle_runtime_error(MemoryError("CUDA out of memory")), RetryableOCRError)
    assert isinstance(map_paddle_runtime_error(TimeoutError("kernel timeout")), RetryableOCRError)
    assert isinstance(map_paddle_runtime_error(RuntimeError("CUBLAS_STATUS_ALLOC_FAILED")), RetryableOCRError)

    class UnidentifiedImageError(Exception):
        pass

    assert isinstance(map_paddle_runtime_error(UnidentifiedImageError("cannot identify image file")), NonRetryableOCRError)
    assert isinstance(map_paddle_runtime_error(ValueError("bad input")), NonRetryableOCRError)


def test_edge_cases_empty_layout_narrow_column_disabled_tiling_and_missing_pil(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Empty reconstruction
    empty_comp = reconstruct_column_aware_text([])
    assert empty_comp.region_count == 0
    assert empty_comp.zone_count == 0
    assert empty_comp.column_aware_text == ""

    # Narrow justified single column must NOT split falsely across intra-column word gaps
    narrow = [
        DetectedOCRRegion(0, "टॅक्सी प्रकल्पाला", 894, 3212, 1259, 3290, 0.99),
        DetectedOCRRegion(1, "जबाबदार धरणे योग्य", 1270, 3209, 1729, 3285, 0.99),
        DetectedOCRRegion(2, "नाही. त्यामुळे", 894, 3310, 1259, 3387, 0.99),
        DetectedOCRRegion(3, "संबंधितांनी काम", 1270, 3305, 1729, 3367, 0.99),
    ]
    narrow_comp = reconstruct_column_aware_text(narrow, page_width_px=6250.0)
    assert narrow_comp.zone_count == 1
    assert narrow_comp.column_aware_text == "टॅक्सी प्रकल्पाला जबाबदार धरणे योग्य\nनाही. त्यामुळे संबंधितांनी काम"

    # Flat v2 payload and missing bbox failure
    flat_v2 = [[[[10, 10], [80, 10], [80, 40], [10, 40]], ("नमस्कार", 0.93)]]
    assert [r.text for r in extract_regions_from_paddle_payload(flat_v2)] == ["नमस्कार"]
    with pytest.raises(NonRetryableOCRError) as exc_bbox:
        extract_regions_from_paddle_payload({"rec_texts": ["अपूर्ण"], "rec_scores": [0.9]})
    assert exc_bbox.value.error_code == "PADDLE_MISSING_BBOX_GEOMETRY"

    # Disabled tiling + disabled evidence
    big_img = _FakeImage(5000, 5000)
    engine_no_tile = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(tiling_enabled=False, save_extraction_evidence=False, evidence_dir=tmp_path),
        payload_loader=lambda _r: (b"bytes", "image/png"),
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(lambda _arr: []),
        image_decoder=lambda _b: big_img,
    )
    res = engine_no_tile.process_page(_make_request())
    assert res.diagnostics["tile_count"] == 1
    assert res.diagnostics["tiling_triggered"] is False
    assert res.diagnostics["evidence_relpath"] is None
    assert res.confidence is None
    assert list(tmp_path.iterdir()) == []

    # Missing PIL dependency when no image_decoder is provided
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.setitem(sys.modules, "PIL.Image", None)
    engine_no_pil = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(save_extraction_evidence=False),
        payload_loader=lambda _r: (b"bytes", "image/png"),
        runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _c: _make_fake_pipeline(lambda _arr: []),
    )
    with pytest.raises(NonRetryableOCRError) as exc_pil:
        engine_no_pil.process_page(_make_request())
    assert exc_pil.value.error_code == "PADDLE_IMAGE_DEPENDENCY_MISSING"


def test_tile_batches_preserve_order_and_cpu_reconstruction(tmp_path):
    from dataclasses import asdict
    from eureka.newspaper.ocr.paddle_gpu import PaddleInferenceResult

    calls = []
    counter = 0

    def predict(images):
        nonlocal counter
        group = images if isinstance(images, list) else [images]
        calls.append(len(group))
        results = []
        for _ in group:
            counter += 1
            results.append({"res": {"rec_texts": [f"मराठी {counter}"], "rec_scores": [0.95],
                                    "rec_boxes": [[8, 8, 30, 18]]}})
        return results

    config = PaddleOCRGPUConfig(tile_batch_size=2, tile_trigger_max_side_px=80,
        tile_max_width_px=64, tile_max_height_px=64, tile_overlap_x_px=8, tile_overlap_y_px=8,
        save_extraction_evidence=False)
    gpu = PaddleOCRGPUEngine(config=config, payload_loader=lambda _: (b"test", "image/png"),
        runtime_probe=_ok_runtime_probe, pipeline_factory=lambda _: _make_fake_pipeline(predict),
        image_decoder=lambda _: _FakeImage(120, 100))
    request = _make_request()
    inference = gpu.infer_page(request)
    assert calls == [2, 2] and len(inference.tile_records) == 4
    payload = json.loads(json.dumps(asdict(inference), ensure_ascii=False))
    cpu = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(**payload["config"]),
        runtime_probe=lambda _: pytest.fail("CPU reconstruction initialized GPU"))
    result = cpu.reconstruct_page(request, PaddleInferenceResult(**payload))
    assert result.diagnostics["tile_count"] == 4
    assert result.diagnostics["tile_batch_size"] == 2
    assert all(f"मराठी {idx}" in result.extracted_text for idx in range(1, 5))
    # Compare with the original one-tile call path on identical injected model output.
    from dataclasses import replace
    calls.clear()
    counter = 0
    baseline = PaddleOCRGPUEngine(config=replace(config, tile_batch_size=1),
        payload_loader=lambda _: (b"test", "image/png"), runtime_probe=_ok_runtime_probe,
        pipeline_factory=lambda _: _make_fake_pipeline(predict), image_decoder=lambda _: _FakeImage(120, 100))
    original = baseline.process_page(request)
    assert calls == [1, 1, 1, 1]
    assert result.extracted_text == original.extracted_text
    assert result.confidence == original.confidence
    assert result.diagnostics["stitching_stats"] == original.diagnostics["stitching_stats"]
