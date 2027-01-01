"""PaddleOCR (PP-OCRv5 / Devanagari) wrapper for Phase 1 Newspaper OCR benchmarking."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..evaluation.normalization import normalize_nfc
from ..evaluation.resources import measure_resources
from .base import BaseOCREngine, EngineDiagnostics, OCRExecutionResult


class PaddleOCREngine(BaseOCREngine):
    """PaddleOCR wrapper supporting PaddleOCR 3.x (PP-OCRv5) and 2.x APIs."""

    engine_name = "paddleocr"
    supported_languages = ["mr", "devanagari", "hi", "en"]

    def __init__(
        self,
        lang: str = "mr",
        ocr_version: Optional[str] = "PP-OCRv5",
        use_textline_orientation: bool = False,
        device: str = "cpu",
        enable_mkldnn: bool = False,
        cpu_threads: int = 2,
        text_detection_model_name: Optional[str] = None,
        text_recognition_model_name: Optional[str] = None,
    ) -> None:
        self.lang = lang
        self.ocr_version = ocr_version
        self.use_textline_orientation = use_textline_orientation
        self.device = device
        self.enable_mkldnn = enable_mkldnn
        self.cpu_threads = cpu_threads
        self.text_detection_model_name = text_detection_model_name
        self.text_recognition_model_name = text_recognition_model_name
        self._instance: Any = None
        self._load_ms: float = 0.0
        self._api_family: str = "unknown"

    def check_availability(self) -> Dict[str, Any]:
        """Verify paddlepaddle and paddleocr imports without downloading weights."""
        try:
            import paddle
            paddle_ver = getattr(paddle, "__version__", "unknown")
        except ImportError as exc:
            return {
                "available": False,
                "reason": f"paddlepaddle not installed: {exc}",
                "paddle_version": None,
                "paddleocr_version": None,
            }

        try:
            import paddleocr
            ocr_ver = getattr(paddleocr, "__version__", "unknown")
        except ImportError as exc:
            return {
                "available": False,
                "reason": f"paddleocr not installed: {exc}",
                "paddle_version": paddle_ver,
                "paddleocr_version": None,
            }

        return {
            "available": True,
            "reason": "ok",
            "paddle_version": paddle_ver,
            "paddleocr_version": ocr_ver,
            "lang": self.lang,
            "ocr_version": self.ocr_version,
        }

    def get_version_info(self) -> Dict[str, str]:
        avail = self.check_availability()
        return {
            "engine_name": self.engine_name,
            "engine_version": f"paddleocr={avail.get('paddleocr_version', 'unavailable')};paddle={avail.get('paddle_version', 'unavailable')}",
            "model_version": f"{self.ocr_version or 'default'}-lang={self.lang}",
        }

    def _ensure_loaded(self) -> Any:
        if self._instance is not None:
            return self._instance

        import paddleocr
        from paddleocr import PaddleOCR

        ocr_ver = str(getattr(paddleocr, "__version__", "0"))
        major = int(ocr_ver.split(".")[0]) if ocr_ver and ocr_ver[0].isdigit() else 2

        with measure_resources() as snap:
            if major >= 3:
                self._api_family = "v3"
                kwargs: Dict[str, Any] = {
                    "lang": self.lang,
                    "use_doc_orientation_classify": False,
                    "use_doc_unwarping": False,
                    "use_textline_orientation": self.use_textline_orientation,
                    "device": self.device,
                    "enable_mkldnn": self.enable_mkldnn,
                    "cpu_threads": self.cpu_threads,
                }
                if self.text_detection_model_name:
                    kwargs["text_detection_model_name"] = self.text_detection_model_name
                if self.text_recognition_model_name:
                    kwargs["text_recognition_model_name"] = self.text_recognition_model_name
                if self.ocr_version and not (self.text_detection_model_name or self.text_recognition_model_name):
                    kwargs["ocr_version"] = self.ocr_version
                self._instance = PaddleOCR(**kwargs)
            else:
                self._api_family = "v2"
                self._instance = PaddleOCR(
                    lang=self.lang,
                    use_angle_cls=self.use_textline_orientation,
                    use_gpu=(self.device != "cpu"),
                    show_log=False,
                )
        self._load_ms = snap.elapsed_ms
        return self._instance

    @staticmethod
    def _extract_lines_v3(results: Any) -> Tuple[List[str], List[float]]:
        texts: List[str] = []
        scores: List[float] = []
        for res in results or []:
            payload = res.json if hasattr(res, "json") else res
            if isinstance(payload, dict) and "res" in payload and isinstance(payload["res"], dict):
                payload = payload["res"]
            if isinstance(payload, dict):
                rec_texts = payload.get("rec_texts") or []
                rec_scores = payload.get("rec_scores") or []
                for idx, txt in enumerate(rec_texts):
                    s_txt = str(txt).strip()
                    if s_txt:
                        texts.append(s_txt)
                        if idx < len(rec_scores):
                            scores.append(float(rec_scores[idx]))
        return texts, scores

    @staticmethod
    def _extract_lines_v2(results: Any) -> Tuple[List[str], List[float]]:
        texts: List[str] = []
        scores: List[float] = []
        for page_res in results or []:
            if not page_res:
                continue
            for line in page_res:
                if len(line) >= 2 and isinstance(line[1], (list, tuple)) and len(line[1]) >= 2:
                    s_txt = str(line[1][0]).strip()
                    if s_txt:
                        texts.append(s_txt)
                        scores.append(float(line[1][1]))
        return texts, scores

    def recognize(self, image_path: Path, languages: Optional[List[str]] = None) -> OCRExecutionResult:
        langs = languages or [self.lang]
        if not image_path.is_file():
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                error=f"Input image not found: {image_path}",
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version="unknown",
                    model_version=str(self.ocr_version or "default"),
                    languages=langs,
                    input_image_format="unknown",
                    runtime_ms=0.0,
                    confidence_scale="paddle_0_to_1_non_comparable",
                ),
            )

        avail = self.check_availability()
        if not avail.get("available"):
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                error=str(avail.get("reason", "PaddleOCR unavailable")),
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=f"paddleocr={avail.get('paddleocr_version')}",
                    model_version=str(self.ocr_version or "default"),
                    languages=langs,
                    input_image_format=image_path.suffix.lstrip(".").upper() or "UNKNOWN",
                    runtime_ms=0.0,
                    confidence_scale="paddle_0_to_1_non_comparable",
                    raw_metadata={"availability": avail},
                ),
            )

        from PIL import Image

        with Image.open(image_path) as img:
            img_format = img.format or image_path.suffix.lstrip(".").upper() or "UNKNOWN"

        try:
            ocr = self._ensure_loaded()
            with measure_resources() as res:
                if self._api_family == "v3" and hasattr(ocr, "predict"):
                    raw_out = list(ocr.predict(str(image_path)))
                    texts, scores = self._extract_lines_v3(raw_out)
                else:
                    raw_out = ocr.ocr(str(image_path), cls=self.use_textline_orientation)
                    texts, scores = self._extract_lines_v2(raw_out)

            raw_text = "\n".join(texts)
            norm_text = normalize_nfc(raw_text)
            mean_conf = round(sum(scores) / len(scores), 4) if scores else None
            ver_info = self.get_version_info()

            return OCRExecutionResult(
                success=True,
                raw_text=raw_text,
                normalized_text=norm_text,
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=ver_info["engine_version"],
                    model_version=ver_info["model_version"],
                    languages=langs,
                    input_image_format=img_format,
                    runtime_ms=res.elapsed_ms,
                    peak_tracemalloc_mb=res.peak_tracemalloc_mb,
                    rss_delta_mb=res.rss_delta_mb,
                    confidence_scale="paddle_0_to_1_non_comparable",
                    mean_confidence=mean_conf,
                    line_count=len(texts),
                    raw_metadata={"model_load_ms": self._load_ms, "api_family": self._api_family},
                ),
            )
        except Exception as exc:
            ver_info = self.get_version_info()
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                error=f"PaddleOCR inference failed: {exc}",
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=ver_info["engine_version"],
                    model_version=ver_info["model_version"],
                    languages=langs,
                    input_image_format=img_format,
                    runtime_ms=0.0,
                    confidence_scale="paddle_0_to_1_non_comparable",
                    raw_metadata={"model_load_ms": self._load_ms, "api_family": self._api_family},
                ),
            )
