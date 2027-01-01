"""Experimental geometry-based reading-order comparator for OCR benchmark evaluation.

Scope & Explicit Limitation:
- Operates strictly inside the offline benchmark evaluation subsystem without modifying
  production worker or ``BaseOCREngine`` behavior.
- Groups detected regions into horizontal visual lines, sorts Left-to-Right within each line,
  and sorts lines Top-to-Bottom using box-height-relative vertical thresholds (rather than
  a fixed pixel constant such as PaddleOCR's 10 px ``sorted_boxes`` threshold).
- **Single-column crop scope only:** Single-column horizontal line sorting does NOT solve
  multi-column newspaper layout segmentation or multi-line table cell grouping.
"""

from __future__ import annotations

import statistics
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class DetectedRegion:
    """Single detected text region with bounding geometry and original emission index."""

    orig_index: int
    text: str
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: Optional[float] = None

    @property
    def width(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(1.0, self.y2 - self.y1)

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2.0


@dataclass(frozen=True)
class GroupedVisualLine:
    """One reconstructed horizontal visual line ordered Left-to-Right."""

    line_index: int
    regions: Tuple[DetectedRegion, ...]
    text: str
    y_center: float


@dataclass(frozen=True)
class ReadingOrderComparison:
    """Preserves original OCR emission order alongside geometry-reconstructed outputs."""

    scope_warning: str
    region_count: int
    grouped_line_count: int
    median_box_height_px: float
    order_changed: bool
    adjacent_inversions: int
    original_lines: Tuple[str, ...]
    original_text: str
    sorted_region_lines: Tuple[str, ...]
    sorted_region_text: str
    grouped_lines: Tuple[GroupedVisualLine, ...]
    reconstructed_text: str
    reordered_indices: Tuple[int, ...] = field(default_factory=tuple)


def _poly_to_bbox(poly: Sequence[Sequence[float]]) -> Tuple[float, float, float, float]:
    xs = [float(pt[0]) for pt in poly]
    ys = [float(pt[1]) for pt in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _extract_paddle_inner_dicts(raw_structured_output: Any) -> List[Dict[str, Any]]:
    """Normalize PaddleOCR structured output (list of dicts or bare dict) into inner result dicts."""
    items = [raw_structured_output] if isinstance(raw_structured_output, dict) else (
        list(raw_structured_output) if isinstance(raw_structured_output, list) else []
    )
    inners: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            candidate = item.get("res", item)
            if isinstance(candidate, dict):
                inners.append(candidate)
        elif isinstance(item, (list, tuple)):
            # Support PaddleOCR v2 nested list format: [[poly, (text, score)], ...]
            rec_texts: List[str] = []
            rec_scores: List[Optional[float]] = []
            dt_polys: List[Any] = []
            for entry in item:
                if (
                    isinstance(entry, (list, tuple))
                    and len(entry) >= 2
                    and isinstance(entry[1], (list, tuple))
                    and len(entry[1]) >= 1
                ):
                    dt_polys.append(entry[0])
                    rec_texts.append(str(entry[1][0]))
                    rec_scores.append(float(entry[1][1]) if len(entry[1]) >= 2 and entry[1][1] is not None else None)
            if rec_texts:
                inners.append({"rec_texts": rec_texts, "rec_scores": rec_scores, "dt_polys": dt_polys})
    return inners


def extract_regions_from_paddle_result(record: Dict[str, Any]) -> List[DetectedRegion]:
    """Extract bounding boxes, texts, and scores from a saved Stage 1/2 or full-page passage JSON."""
    inners = _extract_paddle_inner_dicts(record.get("raw_structured_output"))
    regions: List[DetectedRegion] = []
    running_idx = 0

    for inner in inners:
        rec_texts = inner.get("rec_texts") or []
        rec_scores = inner.get("rec_scores") or []
        rec_boxes = inner.get("rec_boxes") or []
        dt_polys = inner.get("dt_polys") or inner.get("rec_polys") or []

        for idx, raw_text in enumerate(rec_texts):
            orig_idx = running_idx
            running_idx += 1
            text = unicodedata.normalize("NFC", str(raw_text or "")).strip()
            if not text:
                continue
            if idx < len(rec_boxes) and len(rec_boxes[idx]) >= 4:
                x1, y1, x2, y2 = (
                    float(rec_boxes[idx][0]),
                    float(rec_boxes[idx][1]),
                    float(rec_boxes[idx][2]),
                    float(rec_boxes[idx][3]),
                )
            elif idx < len(dt_polys) and dt_polys[idx]:
                x1, y1, x2, y2 = _poly_to_bbox(dt_polys[idx])
            else:
                raise ValueError(
                    f"Missing bounding geometry at index {idx} for passage {record.get('passage_id')!r}."
                )

            conf = float(rec_scores[idx]) if idx < len(rec_scores) and rec_scores[idx] is not None else None
            regions.append(
                DetectedRegion(
                    orig_index=orig_idx,
                    text=text,
                    x1=x1,
                    y1=y1,
                    x2=x2,
                    y2=y2,
                    confidence=conf,
                )
            )
    return regions


def reconstruct_single_column_reading_order(
    regions: Sequence[DetectedRegion],
    *,
    line_tolerance_ratio: float = 0.45,
) -> ReadingOrderComparison:
    """Group regions into visual lines (Y-band) -> L-to-R -> T-to-B while keeping original intact."""
    non_empty = [r for r in regions if r.text.strip()]
    orig_ordered = sorted(non_empty, key=lambda r: r.orig_index)
    orig_lines = tuple(r.text for r in orig_ordered)
    orig_text = "\n".join(orig_lines)

    warning = (
        "Single-column experimental heuristic only: groups visually aligned lines Left-to-Right "
        "and Top-to-Bottom; does NOT segment multi-column articles or multi-line table cells."
    )
    if not orig_ordered:
        return ReadingOrderComparison(
            scope_warning=warning,
            region_count=0,
            grouped_line_count=0,
            median_box_height_px=0.0,
            order_changed=False,
            adjacent_inversions=0,
            original_lines=(),
            original_text="",
            sorted_region_lines=(),
            sorted_region_text="",
            grouped_lines=(),
            reconstructed_text="",
            reordered_indices=(),
        )

    med_h = float(statistics.median([r.height for r in orig_ordered]))
    by_cy = sorted(orig_ordered, key=lambda r: (r.cy, r.x1, r.orig_index))

    raw_line_buckets: List[List[DetectedRegion]] = []
    for region in by_cy:
        best_bucket: Optional[List[DetectedRegion]] = None
        best_cy_diff = float("inf")
        for bucket in reversed(raw_line_buckets):
            bucket_cy = float(statistics.median([x.cy for x in bucket]))
            bucket_y1 = float(statistics.median([x.y1 for x in bucket]))
            bucket_y2 = float(statistics.median([x.y2 for x in bucket]))
            bucket_h = max(1.0, bucket_y2 - bucket_y1)
            overlap = min(bucket_y2, region.y2) - max(bucket_y1, region.y1)
            tol = line_tolerance_ratio * max(med_h, bucket_h)
            cy_diff = abs(region.cy - bucket_cy)
            if cy_diff <= tol and overlap > 0.0:
                if cy_diff < best_cy_diff:
                    best_cy_diff = cy_diff
                    best_bucket = bucket
        if best_bucket is not None:
            best_bucket.append(region)
        else:
            raw_line_buckets.append([region])

    for bucket in raw_line_buckets:
        bucket.sort(key=lambda r: (r.x1, r.y1, r.orig_index))
    raw_line_buckets.sort(
        key=lambda b: (float(statistics.median([x.cy for x in b])), float(statistics.median([x.y1 for x in b])))
    )

    grouped_lines: List[GroupedVisualLine] = []
    sorted_regions: List[DetectedRegion] = []
    for idx, bucket in enumerate(raw_line_buckets):
        sorted_regions.extend(bucket)
        grouped_lines.append(
            GroupedVisualLine(
                line_index=idx,
                regions=tuple(bucket),
                text=" ".join(r.text for r in bucket),
                y_center=round(float(statistics.median([r.cy for r in bucket])), 2),
            )
        )

    reordered_indices = tuple(r.orig_index for r in sorted_regions)
    orig_sequence = tuple(r.orig_index for r in orig_ordered)
    inversions = sum(1 for a, b in zip(reordered_indices, reordered_indices[1:]) if a > b)
    sorted_region_lines = tuple(r.text for r in sorted_regions)
    reconstructed_lines = tuple(gl.text for gl in grouped_lines)

    return ReadingOrderComparison(
        scope_warning=warning,
        region_count=len(orig_ordered),
        grouped_line_count=len(grouped_lines),
        median_box_height_px=round(med_h, 2),
        order_changed=(reordered_indices != orig_sequence),
        adjacent_inversions=inversions,
        original_lines=orig_lines,
        original_text=orig_text,
        sorted_region_lines=sorted_region_lines,
        sorted_region_text="\n".join(sorted_region_lines),
        grouped_lines=tuple(grouped_lines),
        reconstructed_text="\n".join(reconstructed_lines),
        reordered_indices=reordered_indices,
    )


def compare_passage_reading_order(record: Dict[str, Any]) -> ReadingOrderComparison:
    """Convenience wrapper extracting bounding regions from a passage JSON record."""
    regions = extract_regions_from_paddle_result(record)
    return reconstruct_single_column_reading_order(regions)
