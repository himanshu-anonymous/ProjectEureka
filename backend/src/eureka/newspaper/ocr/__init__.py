"""OCR engine interface, deterministic mock, Document AI opt-in, and provisional PaddleOCR GPU adapter."""

from eureka.newspaper.ocr.base import (
    BaseOCREngine,
    NonRetryableOCRError,
    OCRFailureKind,
    OCRPageResult,
    OCRProcessingError,
    PageProcessingRequest,
    RetryableOCRError,
    normalize_ocr_result,
    normalize_ocr_text,
)
from eureka.newspaper.ocr.document_ai import (
    DocumentAIConfig,
    DocumentAIOCREngine,
    extract_ordered_text_and_confidence,
    map_document_ai_error,
)
from eureka.newspaper.ocr.layout import (
    ColumnLayoutReconstruction,
    DetectedOCRRegion,
    GroupedOCRLine,
    OCRLayoutZone,
    TileStitchingSummary,
    compute_overlapping_tiles,
    extract_regions_from_paddle_payload,
    reconstruct_column_aware_text,
    reconstruct_single_column_text,
    stitch_tiled_regions,
)
from eureka.newspaper.ocr.mock import (
    MOCK_TEXT_BANNER,
    DeterministicMockOCREngine,
    MockPageBehavior,
)
from eureka.newspaper.ocr.paddle_gpu import (
    PaddleOCRGPUConfig,
    PaddleOCRGPUEngine,
    PaddleRuntimeInfo,
    map_paddle_runtime_error,
)

__all__ = [
    "BaseOCREngine",
    "ColumnLayoutReconstruction",
    "DetectedOCRRegion",
    "DeterministicMockOCREngine",
    "DocumentAIConfig",
    "DocumentAIOCREngine",
    "GroupedOCRLine",
    "MOCK_TEXT_BANNER",
    "MockPageBehavior",
    "NonRetryableOCRError",
    "OCRFailureKind",
    "OCRLayoutZone",
    "OCRPageResult",
    "OCRProcessingError",
    "PaddleOCRGPUConfig",
    "PaddleOCRGPUEngine",
    "PaddleRuntimeInfo",
    "PageProcessingRequest",
    "RetryableOCRError",
    "TileStitchingSummary",
    "compute_overlapping_tiles",
    "extract_ordered_text_and_confidence",
    "extract_regions_from_paddle_payload",
    "map_document_ai_error",
    "map_paddle_runtime_error",
    "normalize_ocr_result",
    "normalize_ocr_text",
    "reconstruct_column_aware_text",
    "reconstruct_single_column_text",
    "stitch_tiled_regions",
]
