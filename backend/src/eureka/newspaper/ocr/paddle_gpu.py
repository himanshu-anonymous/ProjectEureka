"""Provisional PaddleOCR GPU adapter behind BaseOCREngine (Phase 4D).

Integrates the Phase 4C.7/4C.8 GPU PaddleOCR baseline without importing
``backend/benchmarks/`` or loading ML/image dependencies at module import time:
- Model baseline: ``PP-OCRv5_mobile_det`` + ``devanagari_PP-OCRv5_mobile_rec``
  (note: ``devanagari_PP-OCRv5_mobile_rec`` is shared across Devanagari scripts
  such as Marathi and Hindi, NOT Marathi-exclusive).
- Strict GPU enforcement: rejects ``cpu`` configurations and non-CUDA runtimes
  without silent CPU fallback.
- Runtime ``DBPostProcess.max_candidates`` mutation + readback verification
  (default ``10000``) to prevent bottom-up contour truncation on dense broadsheets.
- Bounded overlapping tiling (``> 4000 px`` trigger, ``<= 3520 px`` tiles,
  ``400 px`` overlap, ``max_tiles_per_page=16``) with coordinate restoration,
  overlap/seam-sliver deduplication, and column-aware reading-order reconstruction.
- Private atomic JSON extraction evidence + zero full-OCR-text logging.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import inspect
import io
import json
import logging
import math
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from eureka.core.config import Settings, get_settings
from eureka.newspaper.enums import NewspaperExtractionMethod
from eureka.newspaper.ocr.base import (
    BaseOCREngine,
    NonRetryableOCRError,
    OCRPageResult,
    OCRProcessingError,
    PageProcessingRequest,
    RetryableOCRError,
    normalize_ocr_result,
)
from eureka.newspaper.ocr.layout import (
    ColumnLayoutReconstruction,
    DetectedOCRRegion,
    TileStitchingSummary,
    compute_overlapping_tiles,
    extract_regions_from_paddle_payload,
    reconstruct_column_aware_text,
    stitch_tiled_regions,
)
from eureka.newspaper.storage import AssetNotFoundError, LocalNewspaperStorage, StorageIntegrityError

logger = logging.getLogger("eureka.newspaper.ocr.paddle_gpu")

IMAGE_EXTENSION_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

DEVANAGARI_SHARED_MODEL_NOTE = (
    "devanagari_PP-OCRv5_mobile_rec is a multilingual Devanagari recognition model shared across "
    "Marathi ('mr'), Hindi ('hi'), and related Devanagari scripts; it is NOT Marathi-exclusive."
)

PROVISIONAL_UNRESOLVED_LIMITATIONS: Tuple[str, ...] = (
    "Tiling defaults (3520 px max tile side, 400 px overlap, >4000 px trigger) are Phase 4C.7-tested "
    "experimental settings without universal validity across arbitrary broadsheet DPIs or layouts.",
    "Wide tokens (such as footer URLs or masthead banners) exceeding the tile overlap width can still "
    "be clipped across tile seams.",
    "Giant, colored, inverse, or stylized display headlines retain scale and recognition trade-offs "
    "under PP-OCRv5_mobile_det (~190 DPI full-page vs 300 DPI tiled).",
    "Production OCR engine selection remains open pending 24/24 verified Marathi ground truth and "
    "multi-engine CER/WER evaluation (Tesseract mar+eng, opt-in Document AI, PaddleOCR GPU).",
)


@dataclass(frozen=True)
class PaddleRuntimeInfo:
    """Verified Paddle/PaddleOCR/PaddleX GPU runtime summary."""

    paddle_version: str
    paddleocr_version: str
    paddlex_version: str
    compiled_with_cuda: bool
    gpu_count: int
    active_device: str


@dataclass(frozen=True)
class PaddleOCRGPUConfig:
    """Validated configuration for the provisional PaddleOCR GPU adapter."""

    det_model_name: str = "PP-OCRv5_mobile_det"
    rec_model_name: str = "devanagari_PP-OCRv5_mobile_rec"
    lang: str = "mr"
    ocr_version: str = "PP-OCRv5"
    device: str = "gpu:0"
    max_candidates: int = 10000
    tiling_enabled: bool = True
    tile_trigger_max_side_px: int = 4000
    tile_max_width_px: int = 3520
    tile_max_height_px: int = 3520
    tile_overlap_x_px: int = 400
    tile_overlap_y_px: int = 400
    max_tiles_per_page: int = 16
    tile_batch_size: int = 1
    recognition_batch_size: int = 0
    save_extraction_evidence: bool = True
    evidence_dir: Optional[Path] = None
    compatible_paddle_prefix: str = "3."
    compatible_paddleocr_prefix: str = "3."
    compatible_paddlex_prefix: str = "3."

    @classmethod
    def from_settings(cls, settings: Optional[Settings] = None) -> "PaddleOCRGPUConfig":
        cfg = settings or get_settings()
        overlap = int(cfg.NEWSPAPER_PADDLE_TILE_OVERLAP_PX)
        return cls(
            det_model_name=(cfg.NEWSPAPER_PADDLE_DET_MODEL or "PP-OCRv5_mobile_det").strip(),
            rec_model_name=(cfg.NEWSPAPER_PADDLE_REC_MODEL or "devanagari_PP-OCRv5_mobile_rec").strip(),
            lang=(cfg.NEWSPAPER_PADDLE_LANG or "mr").strip(),
            ocr_version="PP-OCRv5",
            device=(cfg.NEWSPAPER_PADDLE_DEVICE or "gpu:0").strip(),
            max_candidates=int(cfg.NEWSPAPER_PADDLE_MAX_CANDIDATES),
            tiling_enabled=bool(cfg.NEWSPAPER_PADDLE_TILING_ENABLED),
            tile_trigger_max_side_px=int(cfg.NEWSPAPER_PADDLE_TILE_TRIGGER_MAX_SIDE_PX),
            tile_max_width_px=int(cfg.NEWSPAPER_PADDLE_TILE_MAX_WIDTH_PX),
            tile_max_height_px=int(cfg.NEWSPAPER_PADDLE_TILE_MAX_HEIGHT_PX),
            tile_overlap_x_px=overlap,
            tile_overlap_y_px=overlap,
            max_tiles_per_page=int(cfg.NEWSPAPER_PADDLE_MAX_TILES_PER_PAGE),
            tile_batch_size=int(cfg.NEWSPAPER_PADDLE_TILE_BATCH_SIZE),
            recognition_batch_size=int(cfg.NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE),
            save_extraction_evidence=bool(cfg.NEWSPAPER_OCR_SAVE_EVIDENCE),
            evidence_dir=None,
        )


@dataclass(frozen=True)
class PaddleInferenceResult:
    """JSON-compatible GPU output required by the CPU reconstruction stage."""

    runtime: Dict[str, Any]
    config: Dict[str, Any]
    engine_version: str
    resolved_det_model: Optional[str]
    resolved_rec_model: Optional[str]
    effective_max_candidates: Optional[int]
    page_width: int
    page_height: int
    mime_type: str
    inference_ms: float
    tile_records: List[Dict[str, Any]]


def _infer_image_mime_type(asset_key: str) -> str:
    lower = (asset_key or "").strip().lower()
    for ext, mime in IMAGE_EXTENSION_MIME_TYPES.items():
        if lower.endswith(ext):
            return mime
    raise NonRetryableOCRError(
        f"Unsupported rendered image extension for PaddleOCRGPUEngine: {asset_key!r}",
        error_code="PADDLE_UNSUPPORTED_IMAGE_FORMAT",
    )


def _sanitize_slug(raw_value: str, label: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw_value or "").strip().lower()).strip("-")
    if not cleaned:
        raise NonRetryableOCRError(f"Cannot build safe evidence path from empty {label}.", error_code="INVALID_METADATA")
    return cleaned[:64]


def _format_engine_version(config: PaddleOCRGPUConfig, paddleocr_version: Optional[str] = None) -> str:
    """Build a compact engine_version string strictly <= 128 chars for NewspaperPage.ocr_model_version."""
    po_tag = f":po{paddleocr_version}" if paddleocr_version else ""
    candidate = f"{config.det_model_name}+{config.rec_model_name}@{config.lang}{po_tag}:mc{config.max_candidates}"
    if len(candidate) <= 128:
        return candidate
    compact = f"{config.det_model_name}+{config.rec_model_name}@{config.lang}:mc{config.max_candidates}"
    if len(compact) <= 128:
        return compact
    return compact[:128]


def _resolve_pkg_version(module_obj: Any, dist_names: Sequence[str]) -> str:
    ver = getattr(module_obj, "__version__", None)
    if isinstance(ver, str) and ver.strip():
        return ver.strip()
    for dist_name in dist_names:
        try:
            return importlib.metadata.version(dist_name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return "unknown"


def _parse_gpu_device_spec(device: str) -> Optional[int]:
    """Validate that configured device targets a GPU (rejecting 'cpu' and malformed specs)."""
    norm = (device or "").strip().lower()
    if not norm or norm == "cpu" or norm.startswith("cpu:"):
        raise NonRetryableOCRError(
            "CPU fallback prohibited: PaddleOCRGPUEngine requires an explicit GPU device (e.g. 'gpu:0').",
            error_code="PADDLE_CPU_FALLBACK_FORBIDDEN",
        )
    if norm == "gpu":
        return None
    if norm.startswith("gpu:"):
        idx_part = norm.split(":", 1)[1].strip()
        if not idx_part.isdigit():
            raise NonRetryableOCRError(
                f"Invalid single-GPU device specification {device!r}; expected 'gpu' or 'gpu:<index>'.",
                error_code="PADDLE_INVALID_DEVICE",
            )
        return int(idx_part)
    raise NonRetryableOCRError(
        f"CPU fallback prohibited: unsupported non-GPU device {device!r}.",
        error_code="PADDLE_CPU_FALLBACK_FORBIDDEN",
    )


def _to_jsonable(obj: Any) -> Any:
    """Recursively convert Paddle/NumPy payloads into plain JSON-serializable Python values."""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "json"):
        j_attr = getattr(obj, "json")
        return _to_jsonable(j_attr() if callable(j_attr) else j_attr)
    if isinstance(obj, dict):
        return {
            str(k): _to_jsonable(v)
            for k, v in obj.items()
            if str(k) not in ("output_img", "input_img")
        }
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    if hasattr(obj, "tolist"):
        return obj.tolist()
    if hasattr(obj, "item"):
        return obj.item()
    return str(obj)


def map_paddle_runtime_error(exc: Exception) -> OCRProcessingError:
    """Map Paddle/CUDA/PIL exceptions cleanly to RetryableOCRError or NonRetryableOCRError."""
    if isinstance(exc, OCRProcessingError):
        return exc

    cls_name = type(exc).__name__
    msg = str(exc)
    lower = msg.lower()

    if isinstance(exc, (TimeoutError, MemoryError)):
        return RetryableOCRError(
            f"PaddleOCR GPU transient runtime failure ({cls_name}): {msg}",
            error_code="PADDLE_TRANSIENT_RUNTIME",
            retry_after_seconds=30,
        )

    transient_markers = (
        "out of memory",
        "cuda out of memory",
        "resource exhausted",
        "memory alloc",
        "cuda error",
        "cublas",
        "cudnn",
        "device-side assert",
        "busy",
        "timeout",
    )
    if any(marker in lower for marker in transient_markers):
        return RetryableOCRError(
            f"PaddleOCR GPU transient CUDA/memory failure ({cls_name}): {msg}",
            error_code="PADDLE_GPU_TRANSIENT_FAILURE",
            retry_after_seconds=30,
        )

    if cls_name == "UnidentifiedImageError" or "cannot identify image file" in lower:
        return NonRetryableOCRError(
            f"Rendered page image could not be decoded ({cls_name}): {msg}",
            error_code="PADDLE_INVALID_IMAGE",
        )

    return NonRetryableOCRError(
        f"PaddleOCR GPU non-retryable failure ({cls_name}): {msg}",
        error_code="PADDLE_OCR_ERROR",
    )


def _default_runtime_probe(config: PaddleOCRGPUConfig) -> PaddleRuntimeInfo:
    """Lazily import Paddle packages and inspect CUDA/GPU availability without CPU fallback."""
    try:
        import paddle
        import paddleocr
        import paddlex
    except ImportError as exc:
        raise NonRetryableOCRError(
            f"PaddleOCR GPU runtime dependency missing ({exc}); install isolated GPU worker requirements.",
            error_code="PADDLE_DEPENDENCY_MISSING",
        ) from exc

    paddle_ver = _resolve_pkg_version(paddle, ("paddlepaddle-gpu", "paddlepaddle"))
    ocr_ver = _resolve_pkg_version(paddleocr, ("paddleocr",))
    px_ver = _resolve_pkg_version(paddlex, ("paddlex",))

    compiled = bool(paddle.is_compiled_with_cuda())
    if not compiled:
        return PaddleRuntimeInfo(
            paddle_version=paddle_ver,
            paddleocr_version=ocr_ver,
            paddlex_version=px_ver,
            compiled_with_cuda=False,
            gpu_count=0,
            active_device=str(paddle.get_device()),
        )

    gpu_count = int(paddle.device.cuda.device_count())
    if gpu_count < 1:
        return PaddleRuntimeInfo(
            paddle_version=paddle_ver,
            paddleocr_version=ocr_ver,
            paddlex_version=px_ver,
            compiled_with_cuda=True,
            gpu_count=0,
            active_device=str(paddle.get_device()),
        )

    paddle.device.set_device(config.device)
    active_dev = str(paddle.get_device())
    return PaddleRuntimeInfo(
        paddle_version=paddle_ver,
        paddleocr_version=ocr_ver,
        paddlex_version=px_ver,
        compiled_with_cuda=True,
        gpu_count=gpu_count,
        active_device=active_dev,
    )


def _default_pipeline_factory(config: PaddleOCRGPUConfig) -> Any:
    """Lazily construct PaddleOCR 3.x pipeline with verified PP-OCRv5 mobile Devanagari models."""
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise NonRetryableOCRError(
            f"paddleocr package missing ({exc}); install isolated GPU worker requirements.",
            error_code="PADDLE_DEPENDENCY_MISSING",
        ) from exc

    sig_params = set(inspect.signature(PaddleOCR.__init__).parameters.keys())
    init_kwargs: Dict[str, Any] = {
        "text_detection_model_name": config.det_model_name,
        "text_recognition_model_name": config.rec_model_name,
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        "device": config.device,
    }
    if "lang" in sig_params and config.lang:
        init_kwargs["lang"] = config.lang
    if "ocr_version" in sig_params and not (
        "text_detection_model_name" in init_kwargs or "text_recognition_model_name" in init_kwargs
    ):
        init_kwargs["ocr_version"] = config.ocr_version

    if config.recognition_batch_size:
        if "text_recognition_batch_size" not in sig_params:
            raise NonRetryableOCRError("Installed PaddleOCR does not support recognition batching.",
                                       error_code="PADDLE_BATCH_UNSUPPORTED")
        init_kwargs["text_recognition_batch_size"] = config.recognition_batch_size
    return PaddleOCR(**init_kwargs)


def _normalize_runtime_info(raw: Any) -> PaddleRuntimeInfo:
    if isinstance(raw, PaddleRuntimeInfo):
        return raw
    if isinstance(raw, dict):
        return PaddleRuntimeInfo(
            paddle_version=str(raw.get("paddle_version", "unknown")),
            paddleocr_version=str(raw.get("paddleocr_version", "unknown")),
            paddlex_version=str(raw.get("paddlex_version", "unknown")),
            compiled_with_cuda=bool(raw.get("compiled_with_cuda", False)),
            gpu_count=int(raw.get("gpu_count", 0)),
            active_device=str(raw.get("active_device", "")),
        )
    raise NonRetryableOCRError(
        f"runtime_probe returned unsupported payload type {type(raw).__name__}.",
        error_code="PADDLE_RUNTIME_PROBE_INVALID",
    )


class PaddleOCRGPUEngine(BaseOCREngine):
    """Provisional GPU PaddleOCR adapter behind BaseOCREngine (Phase 4D)."""

    engine_name = "paddleocr_gpu"
    default_extraction_method = NewspaperExtractionMethod.OCR

    def __init__(
        self,
        *,
        config: Optional[PaddleOCRGPUConfig] = None,
        storage: Optional[LocalNewspaperStorage] = None,
        payload_loader: Optional[Callable[[PageProcessingRequest], Tuple[bytes, str]]] = None,
        runtime_probe: Optional[Callable[[PaddleOCRGPUConfig], Any]] = None,
        pipeline_factory: Optional[Callable[[PaddleOCRGPUConfig], Any]] = None,
        image_decoder: Optional[Callable[[bytes], Any]] = None,
        settings: Optional[Settings] = None,
    ) -> None:
        self.config = config or PaddleOCRGPUConfig.from_settings(settings)
        self.engine_version = _format_engine_version(self.config)
        self.storage = storage
        self.payload_loader = payload_loader
        self._runtime_probe = runtime_probe
        self._pipeline_factory = pipeline_factory
        self._image_decoder = image_decoder
        self._settings = settings
        self._adaptive_tile_ceiling = self.config.tile_batch_size

        self._runtime_info: Optional[PaddleRuntimeInfo] = None
        self._pipeline: Any = None
        self._effective_max_candidates: Optional[int] = None
        self._resolved_det_model: Optional[str] = None
        self._resolved_rec_model: Optional[str] = None

    @property
    def is_initialized(self) -> bool:
        return self._pipeline is not None and self._runtime_info is not None

    def verify_gpu_runtime(self) -> PaddleRuntimeInfo:
        """Verify strict GPU/CUDA availability and package version compatibility (no CPU fallback)."""
        target_gpu_idx = _parse_gpu_device_spec(self.config.device)
        probe_fn = self._runtime_probe or _default_runtime_probe
        try:
            info = _normalize_runtime_info(probe_fn(self.config))
        except OCRProcessingError:
            raise
        except Exception as exc:
            raise map_paddle_runtime_error(exc) from exc

        if not info.compiled_with_cuda:
            raise NonRetryableOCRError(
                "PaddlePaddle runtime is not compiled with CUDA; CPU fallback prohibited.",
                error_code="PADDLE_CUDA_UNAVAILABLE",
            )
        if info.gpu_count < 1:
            raise NonRetryableOCRError(
                "No CUDA GPU devices detected (device_count=0); CPU fallback prohibited.",
                error_code="PADDLE_GPU_NOT_FOUND",
            )
        if target_gpu_idx is not None and target_gpu_idx >= info.gpu_count:
            raise NonRetryableOCRError(
                f"Configured GPU device {self.config.device!r} out of range for gpu_count={info.gpu_count}.",
                error_code="PADDLE_GPU_NOT_FOUND",
            )
        if "gpu" not in (info.active_device or "").lower():
            raise NonRetryableOCRError(
                f"Paddle active device {info.active_device!r} is not a GPU device; CPU fallback prohibited.",
                error_code="PADDLE_CPU_FALLBACK_FORBIDDEN",
            )

        version_checks = (
            ("paddle", info.paddle_version, self.config.compatible_paddle_prefix),
            ("paddleocr", info.paddleocr_version, self.config.compatible_paddleocr_prefix),
            ("paddlex", info.paddlex_version, self.config.compatible_paddlex_prefix),
        )
        for pkg_name, actual_ver, required_prefix in version_checks:
            if required_prefix and not str(actual_ver or "").startswith(required_prefix):
                raise NonRetryableOCRError(
                    f"Incompatible {pkg_name} version {actual_ver!r}; expected prefix {required_prefix!r}.",
                    error_code="PADDLE_VERSION_INCOMPATIBLE",
                )

        self._runtime_info = info
        return info

    def _configure_and_verify_pipeline(self, pipeline: Any) -> Tuple[int, Optional[str], Optional[str]]:
        """Apply DBPostProcess.max_candidates with readback verification and inspect resolved models."""
        if self.config.max_candidates < 1:
            raise NonRetryableOCRError(
                f"max_candidates must be >= 1, got {self.config.max_candidates}.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )

        paddlex_pipeline = getattr(pipeline, "paddlex_pipeline", None)
        if paddlex_pipeline is None:
            raise NonRetryableOCRError(
                "PaddleOCR instance lacks 'paddlex_pipeline'; cannot verify DBPostProcess.max_candidates.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )

        text_det_model = getattr(paddlex_pipeline, "text_det_model", None)
        if text_det_model is None:
            raise NonRetryableOCRError(
                "PaddleX pipeline lacks 'text_det_model'; cannot verify DBPostProcess.max_candidates.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )

        post_op = getattr(text_det_model, "post_op", None)
        if post_op is None or not hasattr(post_op, "max_candidates"):
            raise NonRetryableOCRError(
                "PaddleX text_det_model lacks writable 'post_op.max_candidates' attribute.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )

        try:
            setattr(post_op, "max_candidates", int(self.config.max_candidates))
            effective_max_candidates = getattr(post_op, "max_candidates", None)
        except Exception as exc:
            raise NonRetryableOCRError(
                f"Failed to configure post_op.max_candidates={self.config.max_candidates}: {exc}",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            ) from exc

        if effective_max_candidates != int(self.config.max_candidates):
            raise NonRetryableOCRError(
                f"DBPostProcess.max_candidates readback mismatch: expected {self.config.max_candidates}, "
                f"got {effective_max_candidates!r}.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )

        resolved_det: Optional[str] = None
        resolved_rec: Optional[str] = None
        cfg = getattr(paddlex_pipeline, "config", None) or getattr(paddlex_pipeline, "_config", None)
        if isinstance(cfg, dict):
            sub = cfg.get("SubPipelines", {}).get("GeneralOCR", cfg)
            sub_mods = sub.get("SubModules", {}) if isinstance(sub, dict) else {}
            if isinstance(sub_mods.get("TextDetection"), dict):
                resolved_det = sub_mods["TextDetection"].get("model_name")
            if isinstance(sub_mods.get("TextRecognition"), dict):
                resolved_rec = sub_mods["TextRecognition"].get("model_name")

        resolved_det = (
            getattr(paddlex_pipeline, "resolved_det_model", None)
            or resolved_det
            or getattr(text_det_model, "model_name", None)
        )
        text_rec_model = getattr(paddlex_pipeline, "text_rec_model", None)
        resolved_rec = (
            getattr(paddlex_pipeline, "resolved_rec_model", None)
            or resolved_rec
            or (getattr(text_rec_model, "model_name", None) if text_rec_model is not None else None)
        )

        if resolved_det is not None and self.config.det_model_name not in str(resolved_det):
            raise NonRetryableOCRError(
                f"Resolved detection model {resolved_det!r} does not match configured {self.config.det_model_name!r}.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )
        if resolved_rec is not None and self.config.rec_model_name not in str(resolved_rec):
            raise NonRetryableOCRError(
                f"Resolved recognition model {resolved_rec!r} does not match configured {self.config.rec_model_name!r}.",
                error_code="PADDLE_INTERNAL_CONFIG_INCOMPATIBLE",
            )

        return int(effective_max_candidates), (str(resolved_det) if resolved_det is not None else None), (
            str(resolved_rec) if resolved_rec is not None else None
        )

    def ensure_initialized(self) -> Tuple[PaddleRuntimeInfo, Any]:
        """Verify GPU runtime, initialize PaddleOCR pipeline once, and enforce max_candidates."""
        if self._pipeline is not None and self._runtime_info is not None:
            return self._runtime_info, self._pipeline

        info = self.verify_gpu_runtime()
        factory = self._pipeline_factory or _default_pipeline_factory
        try:
            pipeline = factory(self.config)
        except OCRProcessingError:
            raise
        except Exception as exc:
            raise map_paddle_runtime_error(exc) from exc

        eff_mc, resolved_det, resolved_rec = self._configure_and_verify_pipeline(pipeline)
        self._pipeline = pipeline
        self._effective_max_candidates = eff_mc
        self._resolved_det_model = resolved_det
        self._resolved_rec_model = resolved_rec
        self.engine_version = _format_engine_version(self.config, info.paddleocr_version)
        return info, pipeline

    def _load_rendered_image_bytes(self, request: PageProcessingRequest) -> Tuple[bytes, str]:
        if self.payload_loader is not None:
            payload, mime_type = self.payload_loader(request)
            if not payload:
                raise NonRetryableOCRError(
                    f"Empty rendered image payload returned for page {request.page_number}.",
                    error_code="EMPTY_RENDERED_IMAGE",
                )
            return bytes(payload), mime_type

        if not request.rendered_image_key:
            raise NonRetryableOCRError(
                f"Missing rendered_image_key for page {request.page_number}; "
                "PaddleOCRGPUEngine requires a rendered page image.",
                error_code="MISSING_RENDERED_IMAGE",
            )

        if self.storage is None:
            raise NonRetryableOCRError(
                "PaddleOCRGPUEngine requires LocalNewspaperStorage or payload_loader to read rendered images.",
                error_code="PADDLE_NO_STORAGE",
            )

        mime_type = _infer_image_mime_type(request.rendered_image_key)
        try:
            raw_bytes = self.storage.read_bytes(
                request.rendered_image_key,
                expected_sha256=request.rendered_image_sha256,
            )
        except AssetNotFoundError as exc:
            raise NonRetryableOCRError(str(exc), error_code="MISSING_RENDERED_IMAGE") from exc
        except StorageIntegrityError as exc:
            raise NonRetryableOCRError(str(exc), error_code="CORRUPT_RENDERED_IMAGE") from exc

        if not raw_bytes:
            raise NonRetryableOCRError(
                f"Empty rendered page asset: {request.rendered_image_key}",
                error_code="EMPTY_RENDERED_IMAGE",
            )
        return raw_bytes, mime_type

    def _decode_rgb_image(self, raw_bytes: bytes) -> Any:
        if self._image_decoder is not None:
            try:
                return self._image_decoder(raw_bytes)
            except OCRProcessingError:
                raise
            except Exception as exc:
                raise map_paddle_runtime_error(exc) from exc

        try:
            from PIL import Image
        except ImportError as exc:
            raise NonRetryableOCRError(
                f"Pillow (PIL) is required for PaddleOCR image decoding ({exc}); install isolated worker deps.",
                error_code="PADDLE_IMAGE_DEPENDENCY_MISSING",
            ) from exc

        try:
            opened = Image.open(io.BytesIO(raw_bytes))
            if hasattr(type(opened), "__enter__") and hasattr(type(opened), "__exit__"):
                with opened as handle:
                    rgb = handle.convert("RGB")
                    if hasattr(rgb, "load"):
                        rgb.load()
                    return rgb
            rgb = opened.convert("RGB")
            if hasattr(rgb, "load"):
                rgb.load()
            return rgb
        except OCRProcessingError:
            raise
        except Exception as exc:
            raise map_paddle_runtime_error(exc) from exc

    @staticmethod
    def _crop_tile_to_bgr_array(image: Any, tile: Tuple[int, int, int, int], page_w: int, page_h: int) -> Any:
        try:
            import numpy as np
        except ImportError as exc:
            raise NonRetryableOCRError(
                f"NumPy is required for PaddleOCR array conversion ({exc}).",
                error_code="PADDLE_DEPENDENCY_MISSING",
            ) from exc

        tx1, ty1, tx2, ty2 = tile
        crop_img = image if (tx1, ty1, tx2, ty2) == (0, 0, page_w, page_h) else image.crop((tx1, ty1, tx2, ty2))
        arr = np.asarray(crop_img, dtype=np.uint8)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        elif arr.ndim != 3 or arr.shape[2] < 3:
            raise NonRetryableOCRError(
                f"Decoded image array has unexpected shape {arr.shape!r}.",
                error_code="PADDLE_INVALID_IMAGE",
            )
        # PaddleX OCRPipeline uses ReadImage(format="BGR") for file paths and passes
        # np.ndarray inputs straight through unchanged, so convert RGB -> BGR here.
        return np.ascontiguousarray(arr[:, :, :3][:, :, ::-1])

    def _resolve_evidence_target(
        self,
        request: PageProcessingRequest,
    ) -> Optional[Tuple[Path, Path, str]]:
        """Determine (containment_root, target_path, relative_path_str) for private JSON evidence."""
        if not self.config.save_extraction_evidence:
            return None

        if self.config.evidence_dir is not None:
            containment_root = Path(self.config.evidence_dir).resolve()
            prefix = ""
        elif self.storage is not None:
            containment_root = (self.storage.root_dir / "evidence").resolve()
            prefix = "evidence/"
        else:
            return None

        pub_slug = _sanitize_slug(request.publication_code, "publication_code")
        ed_slug = _sanitize_slug(request.edition_code, "edition_code")
        date_part = request.publish_date.strftime("%Y/%m/%d")
        filename = f"page_{request.page_number:04d}_attempt_{request.attempt_number}_{request.page_id.hex[:12]}.json"
        rel_subpath = Path(pub_slug) / date_part / ed_slug / filename
        target = (containment_root / rel_subpath).resolve()
        if not target.is_relative_to(containment_root):
            raise NonRetryableOCRError(
                "Resolved evidence output path escapes private evidence root.",
                error_code="PADDLE_UNSAFE_EVIDENCE_PATH",
            )
        rel_str = f"{prefix}{rel_subpath.as_posix()}"
        return containment_root, target, rel_str

    def _write_private_evidence(
        self,
        *,
        request: PageProcessingRequest,
        page_w: int,
        page_h: int,
        runtime_info: PaddleRuntimeInfo,
        tile_records: Sequence[Dict[str, Any]],
        dedup_regions: Sequence[DetectedOCRRegion],
        stitch_summary: TileStitchingSummary,
        reconstruction: ColumnLayoutReconstruction,
    ) -> Tuple[Optional[str], Optional[str]]:
        resolved = self._resolve_evidence_target(request)
        if resolved is None:
            return None, None

        _, target, rel_str = resolved
        evidence_payload = {
            "schema_version": "phase4d-paddle-gpu-evidence-v1",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "edition_id": str(request.edition_id),
            "page_id": str(request.page_id),
            "page_number": request.page_number,
            "attempt_number": request.attempt_number,
            "engine_name": self.engine_name,
            "engine_version": self.engine_version,
            "runtime": asdict(runtime_info),
            "det_model_name": self.config.det_model_name,
            "rec_model_name": self.config.rec_model_name,
            "resolved_det_model": self._resolved_det_model,
            "resolved_rec_model": self._resolved_rec_model,
            "lang": self.config.lang,
            "effective_max_candidates": self._effective_max_candidates,
            "devanagari_shared_model_note": DEVANAGARI_SHARED_MODEL_NOTE,
            "unresolved_limitations": list(PROVISIONAL_UNRESOLVED_LIMITATIONS),
            "page_width_px": page_w,
            "page_height_px": page_h,
            "raw_regions": [
                {
                    "orig_index": r.orig_index,
                    "text": r.text,
                    "bbox_xyxy": [r.x1, r.y1, r.x2, r.y2],
                    "confidence": r.confidence,
                }
                for r in dedup_regions
            ],
            "raw_emission_text": reconstruction.raw_emission_text,
            "single_column_text": reconstruction.single_column_text,
            "column_aware_text": reconstruction.column_aware_text,
            "zones": [
                {
                    "zone_id": z.zone_id,
                    "zone_type": z.zone_type,
                    "bbox_xyxy": [z.x1, z.y1, z.x2, z.y2],
                    "line_count": len(z.grouped_lines),
                    "region_indices": [r.orig_index for r in z.regions],
                    "text": z.text,
                }
                for z in reconstruction.zones
            ],
            "tiles": list(tile_records),
            "stitching_stats": asdict(stitch_summary),
        }

        encoded = json.dumps(evidence_payload, indent=2, ensure_ascii=False).encode("utf-8")
        evidence_sha256 = hashlib.sha256(encoded).hexdigest()

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        return rel_str, evidence_sha256

    @staticmethod
    def _compute_mean_confidence(regions: Sequence[DetectedOCRRegion]) -> Optional[float]:
        scores: List[float] = []
        for reg in regions:
            if reg.confidence is None:
                continue
            val = float(reg.confidence)
            if math.isfinite(val):
                scores.append(max(0.0, min(1.0, val)))
        if not scores:
            return None
        return max(0.0, min(1.0, round(sum(scores) / len(scores), 4)))

    def process_page(
        self,
        request: PageProcessingRequest,
        *,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> OCRPageResult:
        inference = self.infer_page(request, progress_callback=progress_callback)
        return self.reconstruct_page(request, inference)

    def infer_page(
        self,
        request: PageProcessingRequest,
        *,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> PaddleInferenceResult:
        """Run bounded GPU predictions, preserving tile order and private structured output."""
        runtime_info, pipeline = self.ensure_initialized()
        if (progress_callback is not None and self._settings is not None
                and self._settings.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED):
            progress_callback("model_ready")
        raw_bytes, mime_type = self._load_rendered_image_bytes(request)
        rgb_image = self._decode_rgb_image(raw_bytes)

        size = getattr(rgb_image, "size", None)
        if not isinstance(size, (tuple, list)) or len(size) < 2:
            raise NonRetryableOCRError(
                "Decoded image object lacks valid .size=(width, height).",
                error_code="PADDLE_INVALID_IMAGE",
            )
        page_w, page_h = int(size[0]), int(size[1])
        if page_w <= 0 or page_h <= 0:
            raise NonRetryableOCRError(
                f"Decoded image dimensions must be positive, got {page_w}x{page_h}.",
                error_code="INVALID_IMAGE_DIMENSIONS",
            )

        if self.config.tiling_enabled:
            tiles = compute_overlapping_tiles(
                page_w,
                page_h,
                trigger_max_side_px=self.config.tile_trigger_max_side_px,
                max_tile_width_px=self.config.tile_max_width_px,
                max_tile_height_px=self.config.tile_max_height_px,
                overlap_x_px=self.config.tile_overlap_x_px,
                overlap_y_px=self.config.tile_overlap_y_px,
                max_tiles=self.config.max_tiles_per_page,
            )
        else:
            tiles = [(0, 0, page_w, page_h)]

        t0 = time.perf_counter()
        tile_records: List[Dict[str, Any]] = []

        batch_size = self.config.tile_batch_size
        if self._settings is not None and self._settings.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
            from eureka.newspaper.hardware_resources import probe_hardware, runtime_tile_batch
            snapshot = probe_hardware(include_gpu=True, device=self.config.device)
            batch_size = runtime_tile_batch(snapshot, self._adaptive_tile_ceiling)
        if not 1 <= batch_size <= 8:
            raise ValueError("Tile batch size must be between 1 and 8")
        for start in range(0, len(tiles), batch_size):
            tile_group = tiles[start:start + batch_size]
            images = [self._crop_tile_to_bgr_array(rgb_image, tile, page_w, page_h) for tile in tile_group]
            t_tile_0 = time.perf_counter()
            try:
                raw_out = pipeline.predict(images if len(images) > 1 else images[0])
                outputs = list(raw_out) if raw_out is not None else []
            except OCRProcessingError:
                raise
            except Exception as exc:
                if (self._settings is not None and self._settings.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED
                        and batch_size > 1 and (isinstance(exc, MemoryError) or any(
                            marker in str(exc).lower() for marker in ("out of memory", "resource exhausted", "memory alloc")))):
                    self._adaptive_tile_ceiling = max(1, batch_size // 2)
                    logger.warning("Adaptive GPU tile ceiling reduced to %s after memory pressure", self._adaptive_tile_ceiling)
                raise map_paddle_runtime_error(exc) from exc
            batch_ms = round((time.perf_counter() - t_tile_0) * 1000.0, 2)
            if len(images) > 1 and len(outputs) != len(images):
                raise NonRetryableOCRError(
                    "PaddleOCR batch output count does not match the submitted tiles.",
                    error_code="PADDLE_BATCH_OUTPUT_MISMATCH",
                )
            for offset, tile in enumerate(tile_group):
                idx = start + offset
                tile_id = f"t{idx:02d}"
                raw_out_list = [outputs[offset]] if len(images) > 1 else outputs
                tile_ms = round(batch_ms / len(images), 2)
                serialized_payload = _to_jsonable(raw_out_list)
                tx1, ty1, tx2, ty2 = tile
                tile_records.append(
                    {
                        "tile_id": tile_id,
                        "crop_box_xyxy": [tx1, ty1, tx2, ty2],
                        "width_px": tx2 - tx1,
                        "height_px": ty2 - ty1,
                        "runtime_ms": tile_ms,
                        "batch_runtime_ms": batch_ms,
                        "batch_input_count": len(images),
                        "raw_structured_output": serialized_payload,
                    }
                )
                if progress_callback is not None:
                    progress_callback(f"tile:{idx + 1}/{len(tiles)}")
            del images, outputs, raw_out, raw_out_list

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        logger.info("PaddleOCR GPU inference: edition=%s page=%s tiles=%s batch=%s ms=%.2f",
                    request.edition_id, request.page_number, len(tiles), batch_size, elapsed_ms)
        return PaddleInferenceResult(
            runtime=asdict(runtime_info), config={**_to_jsonable(asdict(self.config)), "tile_batch_size": batch_size},
            engine_version=self.engine_version, resolved_det_model=self._resolved_det_model,
            resolved_rec_model=self._resolved_rec_model, effective_max_candidates=self._effective_max_candidates,
            page_width=page_w, page_height=page_h, mime_type=mime_type,
            inference_ms=elapsed_ms, tile_records=tile_records,
        )

    def reconstruct_page(self, request: PageProcessingRequest, inference: PaddleInferenceResult) -> OCRPageResult:
        """Reconstruct text from GPU-produced regions without initializing Paddle or CUDA."""
        reconstruction_start = time.perf_counter()
        runtime_info = PaddleRuntimeInfo(**inference.runtime)
        if not runtime_info.compiled_with_cuda or _parse_gpu_device_spec(runtime_info.active_device) is None:
            raise NonRetryableOCRError("GPU provenance is missing from the inference result.", error_code="PADDLE_GPU_REQUIRED")
        page_w, page_h = inference.page_width, inference.page_height
        mime_type = inference.mime_type
        self.engine_version = inference.engine_version
        self._effective_max_candidates = inference.effective_max_candidates
        self._resolved_det_model = inference.resolved_det_model
        self._resolved_rec_model = inference.resolved_rec_model
        tile_records = []
        tile_stitch_inputs = []
        for record in inference.tile_records:
            local_regions = extract_regions_from_paddle_payload(record["raw_structured_output"])
            tile_records.append({**record, "local_region_count": len(local_regions)})
            tile_stitch_inputs.append({"tile_id": record["tile_id"], "crop_box_xyxy": record["crop_box_xyxy"],
                                       "regions": local_regions})
        tiles = [record["crop_box_xyxy"] for record in tile_records]
        batch_size = int(inference.config["tile_batch_size"])
        dedup_regions, stitch_summary = stitch_tiled_regions(
            tile_stitch_inputs,
            page_width_px=float(page_w),
            page_height_px=float(page_h),
        )
        reconstruction = reconstruct_column_aware_text(dedup_regions, page_width_px=float(page_w))
        mean_confidence = self._compute_mean_confidence(dedup_regions)
        total_inference_ms = inference.inference_ms

        evidence_relpath, evidence_sha256 = self._write_private_evidence(
            request=request,
            page_w=page_w,
            page_h=page_h,
            runtime_info=runtime_info,
            tile_records=tile_records,
            dedup_regions=dedup_regions,
            stitch_summary=stitch_summary,
            reconstruction=reconstruction,
        )

        logger.info(
            "PaddleOCR GPU extraction completed: edition=%s page=%s tiles=%s regions=%s zones=%s chars=%s ms=%.2f",
            request.edition_id,
            request.page_number,
            len(tiles),
            len(dedup_regions),
            reconstruction.zone_count,
            len(reconstruction.column_aware_text),
            total_inference_ms,
        )

        tiling_triggered = self.config.tiling_enabled and (
            len(tiles) > 1 or max(page_w, page_h) > self.config.tile_trigger_max_side_px
        )
        diagnostics: Dict[str, Any] = {
            "is_mock": False,
            "provisional_baseline": True,
            "engine_name": self.engine_name,
            "paddle_version": runtime_info.paddle_version,
            "paddleocr_version": runtime_info.paddleocr_version,
            "paddlex_version": runtime_info.paddlex_version,
            "det_model_name": self.config.det_model_name,
            "rec_model_name": self.config.rec_model_name,
            "resolved_det_model": self._resolved_det_model,
            "resolved_rec_model": self._resolved_rec_model,
            "ocr_version": self.config.ocr_version,
            "lang": self.config.lang,
            "request_language": request.language,
            "device": runtime_info.active_device,
            "configured_device": self.config.device,
            "gpu_count": runtime_info.gpu_count,
            "effective_max_candidates": self._effective_max_candidates,
            "mime_type": mime_type,
            "page_width_px": page_w,
            "page_height_px": page_h,
            "inference_ms": total_inference_ms,
            "reconstruction_ms": round((time.perf_counter() - reconstruction_start) * 1000.0, 2),
            "tiling_enabled": self.config.tiling_enabled,
            "tiling_triggered": tiling_triggered,
            "tile_count": len(tiles),
            "tile_batch_size": batch_size,
            "configured_recognition_batch_size": self.config.recognition_batch_size or None,
            "tile_dims": [
                {
                    "tile_id": rec["tile_id"],
                    "crop_box_xyxy": rec["crop_box_xyxy"],
                    "width_px": rec["width_px"],
                    "height_px": rec["height_px"],
                }
                for rec in tile_records
            ],
            "overlap_px": {
                "x": self.config.tile_overlap_x_px,
                "y": self.config.tile_overlap_y_px,
            },
            "stitching_stats": asdict(stitch_summary),
            "zone_count": reconstruction.zone_count,
            "fallback_zone_count": reconstruction.fallback_zone_count,
            "raw_emission_line_count": len(reconstruction.raw_emission_lines),
            "single_column_char_count": len(reconstruction.single_column_text),
            "column_aware_char_count": len(reconstruction.column_aware_text),
            "body_box_height_px": reconstruction.body_box_height_px,
            "order_changed_vs_raw": reconstruction.order_changed_vs_raw,
            "order_changed_vs_single_col": reconstruction.order_changed_vs_single_col,
            "devanagari_shared_model_note": DEVANAGARI_SHARED_MODEL_NOTE,
            "unresolved_limitations": list(PROVISIONAL_UNRESOLVED_LIMITATIONS),
            "evidence_relpath": evidence_relpath,
            "evidence_sha256": evidence_sha256,
        }

        return normalize_ocr_result(
            OCRPageResult(
                engine_name=self.engine_name,
                engine_version=self.engine_version,
                extraction_method=NewspaperExtractionMethod.OCR,
                extracted_text=reconstruction.column_aware_text,
                confidence=mean_confidence,
                diagnostics=diagnostics,
            )
        )
