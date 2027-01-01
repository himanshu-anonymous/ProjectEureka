"""Tesseract 5 OCR wrapper for Phase 1 Newspaper OCR benchmarking (mar+eng)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..evaluation.normalization import normalize_nfc
from ..evaluation.resources import measure_resources
from .base import BaseOCREngine, EngineDiagnostics, OCRExecutionResult


class TesseractOCREngine(BaseOCREngine):
    """Tesseract 5 engine wrapper supporting Marathi/Hindi + English (`mar+eng`, `hin+eng`)."""

    engine_name = "tesseract"
    supported_languages = ["mar", "hin", "eng"]

    def __init__(
        self,
        default_languages: Optional[List[str]] = None,
        psm: int = 3,
        oem: int = 3,
        timeout_sec: int = 120,
        tesseract_cmd: Optional[str] = None,
    ) -> None:
        self.default_languages = default_languages or ["mar", "eng"]
        self.psm = psm
        self.oem = oem
        self.timeout_sec = timeout_sec
        self.tesseract_cmd = tesseract_cmd

    def _apply_cmd(self, pytesseract_mod) -> Optional[str]:
        if self.tesseract_cmd:
            pytesseract_mod.pytesseract.tesseract_cmd = self.tesseract_cmd
            return self.tesseract_cmd
        return shutil.which("tesseract")

    def check_availability(self) -> Dict[str, Any]:
        """Verify pytesseract, tesseract binary, and required traineddata."""
        binary = self.tesseract_cmd or shutil.which("tesseract")
        try:
            import pytesseract
        except ImportError as exc:
            return {
                "available": False,
                "reason": f"pytesseract not installed: {exc}",
                "binary": binary,
                "languages": [],
            }

        binary = self._apply_cmd(pytesseract)
        if not binary and not getattr(pytesseract.pytesseract, "tesseract_cmd", None):
            return {
                "available": False,
                "reason": "tesseract executable not found on PATH",
                "binary": None,
                "languages": [],
            }
        if self.tesseract_cmd and not Path(self.tesseract_cmd).is_file():
            return {
                "available": False,
                "reason": f"configured tesseract executable not found: {self.tesseract_cmd}",
                "binary": self.tesseract_cmd,
                "languages": [],
            }

        try:
            version = str(pytesseract.get_tesseract_version())
            installed_langs = list(pytesseract.get_languages(config=""))
        except Exception as exc:
            return {
                "available": False,
                "reason": f"tesseract execution failed: {exc}",
                "binary": binary,
                "languages": [],
            }

        missing_langs = [lang for lang in self.default_languages if lang not in installed_langs]
        return {
            "available": len(missing_langs) == 0,
            "reason": (
                "ok"
                if not missing_langs
                else f"missing required traineddata languages: {missing_langs}"
            ),
            "binary": binary or str(pytesseract.pytesseract.tesseract_cmd),
            "version": version,
            "languages": installed_langs,
            "missing_languages": missing_langs,
        }

    def get_version_info(self) -> Dict[str, str]:
        avail = self.check_availability()
        return {
            "engine_name": self.engine_name,
            "engine_version": str(avail.get("version", "unavailable")),
            "model_version": f"lstm-oem{self.oem}-psm{self.psm}",
        }

    def recognize(self, image_path: Path, languages: Optional[List[str]] = None) -> OCRExecutionResult:
        langs = languages or self.default_languages
        lang_str = "+".join(langs)

        if not image_path.is_file():
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                error=f"Input image not found: {image_path}",
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version="unknown",
                    model_version=f"oem{self.oem}-psm{self.psm}",
                    languages=langs,
                    input_image_format="unknown",
                    runtime_ms=0.0,
                    confidence_scale="tesseract_0_to_100_non_comparable",
                ),
            )

        avail = self.check_availability()
        if not avail.get("available"):
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                error=str(avail.get("reason", "Tesseract unavailable")),
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=str(avail.get("version", "unavailable")),
                    model_version=f"oem{self.oem}-psm{self.psm}",
                    languages=langs,
                    input_image_format=image_path.suffix.lstrip(".").upper() or "UNKNOWN",
                    runtime_ms=0.0,
                    confidence_scale="tesseract_0_to_100_non_comparable",
                    raw_metadata={"availability": avail},
                ),
            )

        import pytesseract
        from PIL import Image

        config = f"--oem {self.oem} --psm {self.psm}"
        img_format = image_path.suffix.lstrip(".").upper() or "UNKNOWN"

        try:
            with measure_resources() as res:
                with Image.open(image_path) as img:
                    img_format = img.format or img_format
                    raw_text = pytesseract.image_to_string(
                        img,
                        lang=lang_str,
                        config=config,
                        timeout=self.timeout_sec,
                    )
                    data = pytesseract.image_to_data(
                        img,
                        lang=lang_str,
                        config=config,
                        output_type=pytesseract.Output.DICT,
                        timeout=self.timeout_sec,
                    )
            confs = [
                float(c)
                for c, txt in zip(data.get("conf", []), data.get("text", []))
                if str(txt).strip() and str(c) != "-1"
            ]
            mean_conf = round(sum(confs) / len(confs), 2) if confs else None
            norm_text = normalize_nfc(raw_text)
            line_count = len([ln for ln in norm_text.splitlines() if ln.strip()])

            return OCRExecutionResult(
                success=True,
                raw_text=raw_text,
                normalized_text=norm_text,
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=str(avail.get("version", "unknown")),
                    model_version=f"tessdata-{lang_str}-oem{self.oem}-psm{self.psm}",
                    languages=langs,
                    input_image_format=img_format,
                    runtime_ms=res.elapsed_ms,
                    peak_tracemalloc_mb=res.peak_tracemalloc_mb,
                    rss_delta_mb=res.rss_delta_mb,
                    confidence_scale="tesseract_0_to_100_non_comparable",
                    mean_confidence=mean_conf,
                    line_count=line_count,
                    raw_metadata={"config": config, "word_conf_samples": len(confs)},
                ),
            )
        except Exception as exc:
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                error=f"Tesseract inference failed: {exc}",
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=str(avail.get("version", "unknown")),
                    model_version=f"tessdata-{lang_str}-oem{self.oem}-psm{self.psm}",
                    languages=langs,
                    input_image_format=img_format,
                    runtime_ms=0.0,
                    confidence_scale="tesseract_0_to_100_non_comparable",
                ),
            )
