"""Geometry-based reading-order reconstruction and overlapping tile stitching (Phase 4D).

Adapted into the production Newspaper OCR subsystem without any dependency on
``backend/benchmarks/`` or heavyweight ML/image libraries.

Scope & Explicit Limitations:
- Uses pure bounding-box geometry, horizontal/vertical projection gutters, and
  gutter-bridging band peeling (no ML layout models or VLMs).
- Preserves raw OCR emission order, single-column baseline reconstruction, and
  column-aware reconstruction strictly separately.
- Multi-column heuristics can be confounded by detector-merged cross-border boxes,
  dense multi-column card grids, or irregular graphic tables; such cases may fall
  back to single-block grouping and are flagged in ``OCRLayoutZone.zone_type``.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eureka.newspaper.ocr.base import NonRetryableOCRError, normalize_ocr_text


@dataclass(frozen=True)
class DetectedOCRRegion:
    """Single detected text region with page-space bounds and original emission index."""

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
    def cx(self) -> float:
        return (self.x1 + self.x2) / 2.0

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2.0


@dataclass(frozen=True)
class GroupedOCRLine:
    """One reconstructed horizontal visual line ordered Left-to-Right."""

    line_index: int
    regions: Tuple[DetectedOCRRegion, ...]
    text: str
    y_center: float


@dataclass(frozen=True)
class OCRLayoutZone:
    """One segmented rectangular reading zone ordered inside the page layout tree."""

    zone_id: str
    zone_type: str  # "headline_banner" | "column_body" | "callout_inset" | "table_or_band" | "fallback_block"
    x1: float
    y1: float
    x2: float
    y2: float
    regions: Tuple[DetectedOCRRegion, ...]
    grouped_lines: Tuple[GroupedOCRLine, ...]
    text: str


@dataclass(frozen=True)
class TileStitchingSummary:
    """Audit metrics for overlapping tile coordinate restoration and seam deduplication."""

    tile_count: int
    raw_non_empty_regions: int
    deduplicated_regions: int
    removed_overlap_duplicates: int
    seam_clipped_suppressed: int
    raw_char_count_sum: int
    deduplicated_region_char_sum: int


@dataclass(frozen=True)
class ColumnLayoutReconstruction:
    """Strictly separates raw emission, single-column baseline, and column-aware outputs."""

    scope_warning: str
    region_count: int
    zone_count: int
    fallback_zone_count: int
    body_box_height_px: float
    median_box_height_px: float
    order_changed_vs_raw: bool
    order_changed_vs_single_col: bool
    raw_emission_lines: Tuple[str, ...]
    raw_emission_text: str
    single_column_lines: Tuple[str, ...]
    single_column_text: str
    column_aware_text: str
    zones: Tuple[OCRLayoutZone, ...]
    reordered_indices: Tuple[int, ...]
    single_column_reordered_indices: Tuple[int, ...]
    single_column_grouped_lines: Tuple[GroupedOCRLine, ...]


_LAYOUT_SCOPE_WARNING = (
    "Lightweight coordinate/whitespace XY-cut + gutter-peel heuristic only (no ML layout model): "
    "separates full-width banners, multi-column prose, and inset callouts, but detector-merged "
    "cross-border boxes or irregular graphic tables can still require fallback/manual review."
)


def _poly_to_bbox(poly: Sequence[Sequence[float]]) -> Tuple[float, float, float, float]:
    xs = [float(pt[0]) for pt in poly]
    ys = [float(pt[1]) for pt in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _is_v2_entry(entry: Any) -> bool:
    return (
        isinstance(entry, (list, tuple))
        and len(entry) >= 2
        and isinstance(entry[0], (list, tuple))
        and isinstance(entry[1], (list, tuple))
        and len(entry[1]) >= 1
        and isinstance(entry[1][0], str)
    )


def _unwrap_paddle_item(item: Any) -> Any:
    if hasattr(item, "json"):
        j_attr = getattr(item, "json")
        item = j_attr() if callable(j_attr) else j_attr
    elif hasattr(item, "res") and not isinstance(item, dict):
        item = getattr(item, "res")
    if isinstance(item, dict) and isinstance(item.get("res"), dict):
        return item["res"]
    return item


def _extract_paddle_inner_dicts(raw_structured_output: Any) -> List[Dict[str, Any]]:
    """Normalize PaddleOCR v3 (.json / dict / res) and v2 nested list payloads into inner dicts."""
    if raw_structured_output is None:
        return []

    if isinstance(raw_structured_output, (list, tuple)):
        if raw_structured_output and _is_v2_entry(raw_structured_output[0]):
            items: List[Any] = [list(raw_structured_output)]
        else:
            items = list(raw_structured_output)
    else:
        items = [raw_structured_output]

    inners: List[Dict[str, Any]] = []
    for raw_item in items:
        candidate = _unwrap_paddle_item(raw_item)
        if isinstance(candidate, dict):
            inners.append(candidate)
        elif isinstance(candidate, (list, tuple)):
            rec_texts: List[str] = []
            rec_scores: List[Optional[float]] = []
            dt_polys: List[Any] = []
            for entry in candidate:
                if _is_v2_entry(entry):
                    dt_polys.append(entry[0])
                    rec_texts.append(str(entry[1][0]))
                    score_val: Optional[float] = None
                    if len(entry[1]) >= 2 and entry[1][1] is not None:
                        score_val = float(entry[1][1])
                    rec_scores.append(score_val)
            if rec_texts:
                inners.append({"rec_texts": rec_texts, "rec_scores": rec_scores, "dt_polys": dt_polys})
    return inners


def extract_regions_from_paddle_payload(raw_structured_output: Any) -> List[DetectedOCRRegion]:
    """Extract NFC-normalized bounding regions from PaddleOCR v3 or v2 structured payloads."""
    inners = _extract_paddle_inner_dicts(raw_structured_output)
    regions: List[DetectedOCRRegion] = []
    running_idx = 0

    for inner in inners:
        rec_texts = inner.get("rec_texts")
        if rec_texts is None:
            rec_texts = []
        rec_scores = inner.get("rec_scores")
        if rec_scores is None:
            rec_scores = []
        rec_boxes = inner.get("rec_boxes")
        if rec_boxes is None:
            rec_boxes = []
        dt_polys = inner.get("dt_polys")
        if dt_polys is None or len(dt_polys) == 0:
            dt_polys = inner.get("rec_polys")
        if dt_polys is None:
            dt_polys = []

        for idx, raw_text in enumerate(rec_texts):
            orig_idx = running_idx
            running_idx += 1
            text = normalize_ocr_text(str(raw_text or "")).strip()
            if not text:
                continue

            if idx < len(rec_boxes) and len(rec_boxes[idx]) >= 4:
                bx1, by1, bx2, by2 = (
                    float(rec_boxes[idx][0]),
                    float(rec_boxes[idx][1]),
                    float(rec_boxes[idx][2]),
                    float(rec_boxes[idx][3]),
                )
                x1, x2 = min(bx1, bx2), max(bx1, bx2)
                y1, y2 = min(by1, by2), max(by1, by2)
            elif idx < len(dt_polys) and len(dt_polys[idx]) > 0:
                x1, y1, x2, y2 = _poly_to_bbox(dt_polys[idx])
            else:
                raise NonRetryableOCRError(
                    f"PaddleOCR payload missing bounding geometry at index {idx}.",
                    error_code="PADDLE_MISSING_BBOX_GEOMETRY",
                )

            conf: Optional[float] = None
            if idx < len(rec_scores) and rec_scores[idx] is not None:
                parsed = float(rec_scores[idx])
                if math.isfinite(parsed):
                    conf = parsed

            regions.append(
                DetectedOCRRegion(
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


def _compute_axis_windows(total_len: int, max_tile_len: int, overlap: int) -> List[Tuple[int, int]]:
    """Partition [0, total_len] into balanced overlapping spans each <= max_tile_len."""
    if total_len <= max_tile_len:
        return [(0, total_len)]

    stride = max_tile_len - overlap
    if stride <= 0:
        raise NonRetryableOCRError(
            f"Invalid tiling geometry: overlap ({overlap}) must be < max_tile_len ({max_tile_len}).",
            error_code="INVALID_TILING_CONFIG",
        )

    tile_count = 1 + math.ceil((total_len - max_tile_len) / stride)
    balanced_len = math.ceil((total_len + (tile_count - 1) * overlap) / tile_count)
    balanced_len = min(max_tile_len, max(1, balanced_len))
    step = balanced_len - overlap
    if step <= 0:
        raise NonRetryableOCRError(
            f"Invalid balanced tile step ({step}) for length={total_len}, max_tile={max_tile_len}, overlap={overlap}.",
            error_code="INVALID_TILING_CONFIG",
        )

    windows: List[Tuple[int, int]] = []
    for idx in range(tile_count):
        if idx == tile_count - 1:
            start = max(0, total_len - balanced_len)
            end = total_len
        else:
            start = idx * step
            end = min(total_len, start + balanced_len)
        windows.append((start, end))
    return windows


def compute_overlapping_tiles(
    image_width: int,
    image_height: int,
    *,
    trigger_max_side_px: int = 4000,
    max_tile_width_px: int = 3520,
    max_tile_height_px: int = 3520,
    overlap_x_px: int = 400,
    overlap_y_px: int = 400,
    max_tiles: int = 16,
) -> List[Tuple[int, int, int, int]]:
    """Compute bounded overlapping (tx1, ty1, tx2, ty2) tiles covering 100% of the page."""
    if image_width <= 0 or image_height <= 0:
        raise NonRetryableOCRError(
            f"Rendered image dimensions must be positive, got {image_width}x{image_height}.",
            error_code="INVALID_IMAGE_DIMENSIONS",
        )
    if (
        trigger_max_side_px <= 0
        or max_tile_width_px <= 0
        or max_tile_height_px <= 0
        or overlap_x_px < 0
        or overlap_y_px < 0
        or max_tiles < 1
    ):
        raise NonRetryableOCRError(
            "Tiling parameters must be positive (and overlap >= 0, max_tiles >= 1).",
            error_code="INVALID_TILING_CONFIG",
        )

    if max(image_width, image_height) <= trigger_max_side_px:
        return [(0, 0, image_width, image_height)]

    x_windows = _compute_axis_windows(image_width, max_tile_width_px, overlap_x_px)
    y_windows = _compute_axis_windows(image_height, max_tile_height_px, overlap_y_px)
    total_tiles = len(x_windows) * len(y_windows)
    if total_tiles > max_tiles:
        raise NonRetryableOCRError(
            f"Computed tile count {total_tiles} ({len(x_windows)}x{len(y_windows)}) exceeds "
            f"max_tiles={max_tiles} for page dimensions {image_width}x{image_height}.",
            error_code="PADDLE_MAX_TILES_EXCEEDED",
        )

    tiles: List[Tuple[int, int, int, int]] = []
    for ty1, ty2 in y_windows:
        for tx1, tx2 in x_windows:
            tiles.append((tx1, ty1, tx2, ty2))
    return tiles


def _merge_intervals(intervals: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    if not intervals:
        return []
    pts = sorted(intervals)
    merged = [pts[0]]
    for a, b in pts[1:]:
        la, lb = merged[-1]
        if a <= lb:
            merged[-1] = (la, max(lb, b))
        else:
            merged.append((a, b))
    return merged


@dataclass(frozen=True)
class _TiledCandidate:
    tile_idx: int
    tile_bounds: Tuple[float, float, float, float]
    local_seq: int
    region: DetectedOCRRegion
    clipped: bool
    inner_margin: float
    area: float


def _parse_tile_entry(entry: Any) -> Tuple[Tuple[float, float, float, float], List[DetectedOCRRegion]]:
    if isinstance(entry, dict):
        crop_box = entry["crop_box_xyxy"]
        if "regions" in entry and entry["regions"] is not None:
            local_regions = list(entry["regions"])
        else:
            local_regions = extract_regions_from_paddle_payload(entry.get("raw_structured_output"))
    elif isinstance(entry, (tuple, list)) and len(entry) == 2:
        crop_box, payload = entry
        local_regions = (
            list(payload)
            if isinstance(payload, (list, tuple)) and payload and isinstance(payload[0], DetectedOCRRegion)
            else extract_regions_from_paddle_payload(payload)
        )
    else:
        crop_box = getattr(entry, "crop_box_xyxy")
        if hasattr(entry, "regions") and getattr(entry, "regions") is not None:
            local_regions = list(getattr(entry, "regions"))
        else:
            local_regions = extract_regions_from_paddle_payload(getattr(entry, "raw_structured_output"))

    tx1, ty1, tx2, ty2 = [float(v) for v in crop_box]
    return (tx1, ty1, tx2, ty2), local_regions


def stitch_tiled_regions(
    tile_outputs: Sequence[Any],
    *,
    page_width_px: Optional[float] = None,
    page_height_px: Optional[float] = None,
    edge_margin_px: float = 4.0,
    overlap_min_area_ratio: float = 0.45,
) -> Tuple[List[DetectedOCRRegion], TileStitchingSummary]:
    """Translate tile-local OCR detections to page coordinates and deduplicate seam overlaps.

    Prefers unclipped interior detections over tile-boundary clipped splits, and suppresses
    horizontal row-seam clipped slivers spanned horizontally by unclipped adjacent boxes.
    """
    if not tile_outputs:
        return [], TileStitchingSummary(0, 0, 0, 0, 0, 0, 0)

    parsed_tiles = [_parse_tile_entry(tile) for tile in tile_outputs]
    tile_bounds_list = [bounds for bounds, _ in parsed_tiles]

    page_w = float(page_width_px) if page_width_px is not None else max(b[2] for b in tile_bounds_list)
    page_h = float(page_height_px) if page_height_px is not None else max(b[3] for b in tile_bounds_list)

    candidates: List[_TiledCandidate] = []
    raw_char_sum = 0
    seq = 0
    for tile_idx, ((tx1, ty1, tx2, ty2), local_regions) in enumerate(parsed_tiles):
        tile_w, tile_h = tx2 - tx1, ty2 - ty1
        for lr in local_regions:
            if not lr.text.strip():
                continue
            raw_char_sum += len(lr.text)
            gx1, gy1, gx2, gy2 = lr.x1 + tx1, lr.y1 + ty1, lr.x2 + tx1, lr.y2 + ty1
            inner_dists: List[float] = []
            if tx1 > 0:
                inner_dists.append(lr.x1)
            if tx2 < page_w:
                inner_dists.append(tile_w - lr.x2)
            if ty1 > 0:
                inner_dists.append(lr.y1)
            if ty2 < page_h:
                inner_dists.append(tile_h - lr.y2)
            min_margin = min(inner_dists) if inner_dists else float("inf")
            clipped = min_margin <= edge_margin_px
            candidates.append(
                _TiledCandidate(
                    tile_idx=tile_idx,
                    tile_bounds=(tx1, ty1, tx2, ty2),
                    local_seq=seq,
                    region=DetectedOCRRegion(
                        orig_index=seq,
                        text=lr.text,
                        x1=gx1,
                        y1=gy1,
                        x2=gx2,
                        y2=gy2,
                        confidence=lr.confidence,
                    ),
                    clipped=clipped,
                    inner_margin=min_margin,
                    area=max(1.0, (gx2 - gx1) * (gy2 - gy1)),
                )
            )
            seq += 1

    if len(parsed_tiles) == 1:
        dedup_regions = [
            DetectedOCRRegion(
                orig_index=idx,
                text=c.region.text,
                x1=c.region.x1,
                y1=c.region.y1,
                x2=c.region.x2,
                y2=c.region.y2,
                confidence=c.region.confidence,
            )
            for idx, c in enumerate(candidates)
        ]
        summary = TileStitchingSummary(
            tile_count=1,
            raw_non_empty_regions=len(candidates),
            deduplicated_regions=len(dedup_regions),
            removed_overlap_duplicates=0,
            seam_clipped_suppressed=0,
            raw_char_count_sum=raw_char_sum,
            deduplicated_region_char_sum=sum(len(r.text) for r in dedup_regions),
        )
        return dedup_regions, summary

    ranked = sorted(
        candidates,
        key=lambda c: (
            0 if c.clipped else 1,
            min(c.inner_margin, 1000.0),
            c.area,
            c.region.confidence if c.region.confidence is not None else 0.0,
            -c.local_seq,
        ),
        reverse=True,
    )

    tile_overlap_boxes: List[List[Tuple[float, float, float, float]]] = [[] for _ in parsed_tiles]
    for i, (ax1, ay1, ax2, ay2) in enumerate(tile_bounds_list):
        for j, (bx1, by1, bx2, by2) in enumerate(tile_bounds_list):
            if i != j and ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2:
                tile_overlap_boxes[i].append((max(ax1, bx1), max(ay1, by1), min(ax2, bx2), min(ay2, by2)))

    kept: List[_TiledCandidate] = []
    kept_overlap_candidates: List[_TiledCandidate] = []
    suppressed_clipped = 0

    for cand in ranked:
        cr = cand.region
        in_overlap_strip = any(
            cr.x1 < ox2 and ox1 < cr.x2 and cr.y1 < oy2 and oy1 < cr.y2
            for ox1, oy1, ox2, oy2 in tile_overlap_boxes[cand.tile_idx]
        )
        is_dup = False
        if in_overlap_strip:
            for existing in kept_overlap_candidates:
                if existing.tile_idx == cand.tile_idx:
                    continue
                er = existing.region
                ix1, iy1 = max(cr.x1, er.x1), max(cr.y1, er.y1)
                ix2, iy2 = min(cr.x2, er.x2), min(cr.y2, er.y2)
                if ix2 <= ix1 or iy2 <= iy1:
                    continue
                inter = (ix2 - ix1) * (iy2 - iy1)
                min_a = min(cand.area, existing.area)
                y_ov = (iy2 - iy1) / max(1.0, min(cr.height, er.height))
                x_ov = (ix2 - ix1) / max(1.0, min(max(1.0, cr.width), max(1.0, er.width)))
                if inter / min_a >= overlap_min_area_ratio and y_ov >= 0.45 and x_ov >= 0.40:
                    etx1, ety1, etx2, ety2 = existing.tile_bounds
                    inside_existing_tile = (
                        cr.x1 >= etx1 - 2.0
                        and cr.x2 <= etx2 + 2.0
                        and cr.y1 >= ety1 - 2.0
                        and cr.y2 <= ety2 + 2.0
                    )
                    if inside_existing_tile or cand.area <= 2.5 * existing.area:
                        is_dup = True
                        break

            if not is_dup and cand.clipped:
                # Phase 4C.7/4C.8 horizontal row-seam clipped-sliver suppression:
                # If a seam-clipped box spans across multiple unclipped boxes inside one adjacent tile
                # on the same Y-band (aggregate X coverage >= 0.65, vertical overlap >= 0.70), suppress it.
                x_spans_by_tile: Dict[int, List[Tuple[float, float]]] = {}
                for existing in kept_overlap_candidates:
                    if existing.tile_idx == cand.tile_idx:
                        continue
                    er = existing.region
                    etx1, ety1, etx2, ety2 = existing.tile_bounds
                    if not (
                        cr.x1 >= etx1 - 2.0
                        and cr.x2 <= etx2 + 2.0
                        and cr.y1 >= ety1 - 2.0
                        and cr.y2 <= ety2 + 2.0
                    ):
                        continue
                    ix1, iy1 = max(cr.x1, er.x1), max(cr.y1, er.y1)
                    ix2, iy2 = min(cr.x2, er.x2), min(cr.y2, er.y2)
                    if ix2 <= ix1 or iy2 <= iy1:
                        continue
                    if (iy2 - iy1) / max(1.0, cr.height) >= 0.70:
                        x_spans_by_tile.setdefault(existing.tile_idx, []).append((ix1, ix2))
                for spans in x_spans_by_tile.values():
                    covered_x = sum(b - a for a, b in _merge_intervals(spans))
                    if covered_x / max(1.0, cr.width) >= 0.65:
                        is_dup = True
                        break

        if is_dup:
            if cand.clipped:
                suppressed_clipped += 1
        else:
            kept.append(cand)
            if in_overlap_strip:
                kept_overlap_candidates.append(cand)

    kept.sort(key=lambda c: c.local_seq)
    dedup_regions = [
        DetectedOCRRegion(
            orig_index=idx,
            text=c.region.text,
            x1=c.region.x1,
            y1=c.region.y1,
            x2=c.region.x2,
            y2=c.region.y2,
            confidence=c.region.confidence,
        )
        for idx, c in enumerate(kept)
    ]
    summary = TileStitchingSummary(
        tile_count=len(parsed_tiles),
        raw_non_empty_regions=len(candidates),
        deduplicated_regions=len(dedup_regions),
        removed_overlap_duplicates=len(candidates) - len(dedup_regions),
        seam_clipped_suppressed=suppressed_clipped,
        raw_char_count_sum=raw_char_sum,
        deduplicated_region_char_sum=sum(len(r.text) for r in dedup_regions),
    )
    return dedup_regions, summary


def reconstruct_single_column_text(
    regions: Sequence[DetectedOCRRegion],
    *,
    line_tolerance_ratio: float = 0.45,
) -> Tuple[Tuple[GroupedOCRLine, ...], Tuple[str, ...], str, Tuple[int, ...], float]:
    """Group regions into visual lines (Y-band) -> L-to-R -> T-to-B as a single-column baseline."""
    orig_ordered = sorted((r for r in regions if r.text.strip()), key=lambda r: r.orig_index)
    if not orig_ordered:
        return (), (), "", (), 0.0

    med_h = float(statistics.median([r.height for r in orig_ordered]))
    by_cy = sorted(orig_ordered, key=lambda r: (r.cy, r.x1, r.orig_index))

    raw_line_buckets: List[List[DetectedOCRRegion]] = []
    for region in by_cy:
        best_bucket: Optional[List[DetectedOCRRegion]] = None
        best_cy_diff = float("inf")
        for bucket in reversed(raw_line_buckets):
            bucket_cy = float(statistics.median([x.cy for x in bucket]))
            bucket_y1 = float(statistics.median([x.y1 for x in bucket]))
            bucket_y2 = float(statistics.median([x.y2 for x in bucket]))
            bucket_h = max(1.0, bucket_y2 - bucket_y1)
            overlap = min(bucket_y2, region.y2) - max(bucket_y1, region.y1)
            tol = line_tolerance_ratio * max(med_h, bucket_h)
            cy_diff = abs(region.cy - bucket_cy)
            if cy_diff <= tol and overlap > 0.0 and cy_diff < best_cy_diff:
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

    grouped_lines: List[GroupedOCRLine] = []
    sorted_regions: List[DetectedOCRRegion] = []
    for idx, bucket in enumerate(raw_line_buckets):
        sorted_regions.extend(bucket)
        grouped_lines.append(
            GroupedOCRLine(
                line_index=idx,
                regions=tuple(bucket),
                text=" ".join(r.text for r in bucket),
                y_center=round(float(statistics.median([r.cy for r in bucket])), 2),
            )
        )

    lines = tuple(gl.text for gl in grouped_lines)
    reordered = tuple(r.orig_index for r in sorted_regions)
    return tuple(grouped_lines), lines, "\n".join(lines), reordered, round(med_h, 2)


def _robust_body_height(regions: Sequence[DetectedOCRRegion]) -> float:
    heights = sorted(r.height for r in regions if r.height >= 8.0)
    if not heights:
        heights = sorted(r.height for r in regions)
    if not heights:
        return 1.0
    if len(heights) >= 6:
        lo = len(heights) // 4
        hi = max(lo + 1, (3 * len(heights)) // 4)
        return max(1.0, float(statistics.median(heights[lo:hi])))
    return max(1.0, float(statistics.median(heights)))


def _is_tiny_artifact(region: DetectedOCRRegion, body_h: float) -> bool:
    return region.height < 0.35 * body_h and region.width < 1.5 * body_h and len(region.text) <= 2


def _is_tiny_gutter_speck(region: DetectedOCRRegion, body_h: float) -> bool:
    return region.width <= 0.30 * body_h and len(region.text) <= 2


def _reconstruct_leaf_lines(
    regions: Sequence[DetectedOCRRegion],
    *,
    body_h: float,
    line_tolerance_ratio: float = 0.45,
    min_vertical_overlap_ratio: float = 0.25,
) -> Tuple[Tuple[DetectedOCRRegion, ...], Tuple[GroupedOCRLine, ...]]:
    """Group regions within one leaf zone into visual lines (L->R, T->B) with local scale bounds."""
    if not regions:
        return (), ()

    non_tiny = [r for r in regions if not _is_tiny_artifact(r, body_h)]
    tiny = [r for r in regions if _is_tiny_artifact(r, body_h)]

    subsumed_map: Dict[int, List[DetectedOCRRegion]] = {}
    free_tiny: List[DetectedOCRRegion] = []
    for tr in tiny:
        host = next(
            (
                hr
                for hr in non_tiny
                if tr.x1 >= hr.x1 - 2.0 and tr.x2 <= hr.x2 + 2.0 and tr.y1 >= hr.y1 - 2.0 and tr.y2 <= hr.y2 + 2.0
            ),
            None,
        )
        if host is not None:
            subsumed_map.setdefault(host.orig_index, []).append(tr)
        else:
            free_tiny.append(tr)

    active = sorted(non_tiny + free_tiny, key=lambda r: (r.cy, r.x1, r.orig_index))
    buckets: List[List[DetectedOCRRegion]] = []
    bucket_stats: List[Tuple[float, float, float, float]] = []

    for reg in active:
        best_idx: Optional[int] = None
        best_cy_diff = float("inf")
        for b_idx in range(len(buckets) - 1, -1, -1):
            b_cy, b_y1, b_y2, b_h = bucket_stats[b_idx]
            if reg.cy - b_cy > 6.0 * max(body_h, reg.height):
                break
            overlap = min(b_y2, reg.y2) - max(b_y1, reg.y1)
            if overlap <= 0.0:
                continue
            min_h = max(1.0, min(b_h, reg.height))
            tol_h = min(max(body_h, b_h), max(reg.height, b_h))
            tol = line_tolerance_ratio * max(tol_h, min(b_h, reg.height))
            if overlap / min_h >= min_vertical_overlap_ratio and (
                abs(reg.cy - b_cy) <= tol or overlap / min_h >= 0.65
            ):
                cy_diff = abs(reg.cy - b_cy)
                if cy_diff < best_cy_diff:
                    best_cy_diff = cy_diff
                    best_idx = b_idx
        if best_idx is not None:
            bucket = buckets[best_idx]
            bucket.append(reg)
            n_bcy = float(statistics.median([x.cy for x in bucket]))
            n_by1 = float(statistics.median([x.y1 for x in bucket]))
            n_by2 = float(statistics.median([x.y2 for x in bucket]))
            bucket_stats[best_idx] = (n_bcy, n_by1, n_by2, max(1.0, n_by2 - n_by1))
        else:
            buckets.append([reg])
            bucket_stats.append((reg.cy, reg.y1, reg.y2, reg.height))

    for bucket in buckets:
        bucket.sort(key=lambda r: (r.x1, r.y1, r.orig_index))
    buckets.sort(
        key=lambda b: (float(statistics.median([x.cy for x in b])), float(statistics.median([x.y1 for x in b])))
    )

    ordered_regs: List[DetectedOCRRegion] = []
    grouped: List[GroupedOCRLine] = []
    for idx, bucket in enumerate(buckets):
        expanded: List[DetectedOCRRegion] = []
        for reg in bucket:
            expanded.append(reg)
            if reg.orig_index in subsumed_map:
                expanded.extend(sorted(subsumed_map[reg.orig_index], key=lambda s: (s.x1, s.orig_index)))
        ordered_regs.extend(expanded)
        grouped.append(
            GroupedOCRLine(
                line_index=idx,
                regions=tuple(expanded),
                text=" ".join(r.text for r in bucket),
                y_center=round(float(statistics.median([r.cy for r in bucket])), 2),
            )
        )
    return tuple(ordered_regs), tuple(grouped)


def _core_x_interval(region: DetectedOCRRegion, body_h: float) -> Tuple[float, float]:
    pad_x = min(0.08 * region.width, 0.08 * body_h)
    x1 = region.x1 + pad_x
    x2 = region.x2 - pad_x
    return (x1, x2) if x2 > x1 else (region.x1, region.x2)


def _core_y_interval(region: DetectedOCRRegion, body_h: float) -> Tuple[float, float]:
    pad_y = min(0.10 * region.height, 0.08 * body_h)
    y1 = region.y1 + pad_y
    y2 = region.y2 - pad_y
    return (y1, y2) if y2 > y1 else (region.y1, region.y2)


def _count_y_bands(regions: Sequence[DetectedOCRRegion], body_h: float) -> int:
    if not regions:
        return 0
    return len(_merge_intervals([_core_y_interval(r, body_h) for r in regions]))


def _is_headline_word_gap_at_x(regions: Sequence[DetectedOCRRegion], cut_x: float, body_h: float) -> bool:
    tall_left = [
        r for r in regions if r.height >= 1.35 * body_h and r.x2 <= cut_x and (cut_x - r.x2) < 0.60 * r.height
    ]
    if not tall_left:
        return False
    tall_right = [
        r for r in regions if r.height >= 1.35 * body_h and r.x1 >= cut_x and (r.x1 - cut_x) < 0.60 * r.height
    ]
    for lr in tall_left:
        for rr in tall_right:
            min_pair_h = min(lr.height, rr.height)
            max_pair_h = max(lr.height, rr.height)
            if min_pair_h < 0.55 * max_pair_h:
                continue
            overlap_y = min(lr.y2, rr.y2) - max(lr.y1, rr.y1)
            if overlap_y / max(1.0, min_pair_h) >= 0.25 and (rr.x1 - lr.x2) < 0.60 * min_pair_h:
                return True
    return False


def _find_y_cuts(
    regions: Sequence[DetectedOCRRegion],
    body_h: float,
    min_gap_ratio: float = 0.50,
) -> List[Tuple[float, float]]:
    if len(regions) < 2:
        return []
    merged = _merge_intervals([_core_y_interval(r, body_h) for r in regions])
    min_gap = max(4.0, min_gap_ratio * body_h)
    return [
        ((prev_y2 + next_y1) / 2.0, next_y1 - prev_y2)
        for (_, prev_y2), (next_y1, _) in zip(merged, merged[1:])
        if next_y1 - prev_y2 >= min_gap
    ]


def _find_x_gutters(
    regions: Sequence[DetectedOCRRegion],
    body_h: float,
    min_gutter_ratio: float = 0.16,
    min_col_width_ratio: float = 2.8,
) -> List[Tuple[float, float]]:
    sig_regs = [r for r in regions if not _is_tiny_gutter_speck(r, body_h)]
    if len(sig_regs) < 2:
        return []

    merged = _merge_intervals([_core_x_interval(r, body_h) for r in sig_regs])
    min_gutter = max(4.0, min_gutter_ratio * body_h)
    min_col_w = min_col_width_ratio * body_h

    gutters: List[Tuple[float, float]] = []
    for (_, prev_x2), (next_x1, _) in zip(merged, merged[1:]):
        gutter_w = next_x1 - prev_x2
        if gutter_w < min_gutter:
            continue
        cut_x = (prev_x2 + next_x1) / 2.0
        left_regs = [r for r in sig_regs if r.cx < cut_x]
        right_regs = [r for r in sig_regs if r.cx >= cut_x]
        if not left_regs or not right_regs:
            continue
        left_w = max(r.x2 for r in left_regs) - min(r.x1 for r in left_regs)
        right_w = max(r.x2 for r in right_regs) - min(r.x1 for r in right_regs)
        if left_w < min_col_w or right_w < min_col_w:
            continue
        left_lines_cnt = _count_y_bands(left_regs, body_h)
        right_lines_cnt = _count_y_bands(right_regs, body_h)
        min_lines_req = 2 if gutter_w >= 0.45 * body_h else (3 if gutter_w >= 0.25 * body_h else 4)
        both_multi = left_lines_cnt >= min_lines_req and right_lines_cnt >= min_lines_req
        table_cell_pair = (
            (left_lines_cnt >= 3 and right_lines_cnt >= 1 and right_w >= 4.0 * body_h and gutter_w >= 0.22 * body_h)
            or (right_lines_cnt >= 3 and left_lines_cnt >= 1 and left_w >= 4.0 * body_h and gutter_w >= 0.22 * body_h)
        )
        if not (both_multi or table_cell_pair):
            continue
        if _is_headline_word_gap_at_x(sig_regs, cut_x, body_h):
            continue
        gutters.append((prev_x2, next_x1))
    return gutters


def _find_best_peel_gutter(
    regions: Sequence[DetectedOCRRegion],
    body_h: float,
    min_col_width_ratio: float = 2.8,
) -> Optional[Tuple[float, List[DetectedOCRRegion]]]:
    sig_regs = [r for r in regions if not _is_tiny_gutter_speck(r, body_h)]
    if len(sig_regs) < 4 or (max(r.x2 for r in sig_regs) - min(r.x1 for r in sig_regs)) < 4.5 * body_h:
        return None

    _, rough_lines = _reconstruct_leaf_lines(sig_regs, body_h=body_h)
    if len(rough_lines) < 3:
        return None

    candidate_xs = sorted(
        (a.x2 + b.x1) / 2.0
        for gl in rough_lines
        for a, b in zip(gl.regions, gl.regions[1:])
        if b.x1 - a.x2 >= 0.15 * body_h
    )
    if not candidate_xs:
        return None

    dedup_xs: List[float] = []
    for cx in candidate_xs:
        if not dedup_xs or cx - dedup_xs[-1] > 0.25 * body_h:
            dedup_xs.append(cx)

    min_col_w = min_col_width_ratio * body_h
    best_score = -1.0
    best_x: Optional[float] = None
    best_bridging: List[DetectedOCRRegion] = []

    for cx in dedup_xs:
        bridging = [
            r for r in sig_regs if (lambda ix1, ix2: ix1 < cx < ix2)(*_core_x_interval(r, body_h))
        ]
        bridging_line_ids = {gl.line_index for gl in rough_lines if any(r in bridging for r in gl.regions)}
        for gl in rough_lines:
            line_h = float(statistics.median([r.height for r in gl.regions]))
            if line_h >= 1.35 * body_h and any(
                a.x2 <= cx <= b.x1 and (b.x1 - a.x2) < 0.60 * line_h
                for a, b in zip(gl.regions, gl.regions[1:])
            ):
                bridging_line_ids.add(gl.line_index)
        if not bridging_line_ids:
            continue

        sorted_bids = sorted(bridging_line_ids)
        is_edge_banner = (sorted_bids == list(range(len(sorted_bids)))) or (
            sorted_bids == list(range(len(rough_lines) - len(sorted_bids), len(rough_lines)))
        )
        bridge_ratio = len(bridging_line_ids) / float(len(rough_lines))
        if bridge_ratio > (0.50 if is_edge_banner else 0.30):
            continue

        bridging_set = {id(r) for gl in rough_lines if gl.line_index in bridging_line_ids for r in gl.regions}
        non_bridging = [r for r in sig_regs if id(r) not in bridging_set]
        left = [r for r in non_bridging if r.cx < cx]
        right = [r for r in non_bridging if r.cx >= cx]
        if not left or not right:
            continue
        if (max(r.x2 for r in left) - min(r.x1 for r in left)) < min_col_w:
            continue
        if (max(r.x2 for r in right) - min(r.x1 for r in right)) < min_col_w:
            continue
        left_cnt = _count_y_bands(left, body_h)
        right_cnt = _count_y_bands(right, body_h)
        if left_cnt < 2 or right_cnt < 2:
            continue
        score = min(left_cnt, right_cnt) * (1.0 - bridge_ratio)
        if score > best_score:
            best_score = score
            best_x = cx
            best_bridging = [r for gl in rough_lines if gl.line_index in bridging_line_ids for r in gl.regions]

    return (best_x, best_bridging) if best_x is not None else None


def _classify_leaf_zone(
    regions: Sequence[DetectedOCRRegion],
    grouped_lines: Sequence[GroupedOCRLine],
    body_h: float,
    page_w: float,
    is_fallback: bool,
) -> str:
    if is_fallback:
        return "fallback_block"
    max_h = max(r.height for r in regions)
    width = max(r.x2 for r in regions) - min(r.x1 for r in regions)
    if max_h >= 1.45 * body_h and len(grouped_lines) <= 4 and width >= 0.22 * page_w:
        return "headline_banner"
    if width >= 0.22 * page_w:
        wide_gap_lines = sum(
            1
            for gl in grouped_lines
            if any((b.x1 - a.x2) >= 1.5 * body_h for a, b in zip(gl.regions, gl.regions[1:]))
        )
        if wide_gap_lines >= 2:
            return "table_or_band"
    return "column_body"


def _make_leaf_zone(
    regions: Sequence[DetectedOCRRegion],
    *,
    zone_id: str,
    body_h: float,
    page_w: float,
    zone_type_override: Optional[str] = None,
    is_fallback: bool = False,
) -> OCRLayoutZone:
    ord_regs, gls = _reconstruct_leaf_lines(regions, body_h=body_h)
    ztype = zone_type_override or _classify_leaf_zone(ord_regs, gls, body_h, page_w, is_fallback=is_fallback)
    return OCRLayoutZone(
        zone_id=zone_id,
        zone_type=ztype,
        x1=min(r.x1 for r in ord_regs),
        y1=min(r.y1 for r in ord_regs),
        x2=max(r.x2 for r in ord_regs),
        y2=max(r.y2 for r in ord_regs),
        regions=ord_regs,
        grouped_lines=gls,
        text="\n".join(gl.text for gl in gls),
    )


def _recursive_xy_partition(
    regions: Sequence[DetectedOCRRegion],
    *,
    body_h: float,
    page_w: float,
    depth: int = 0,
    zone_prefix: str = "z",
) -> List[OCRLayoutZone]:
    if not regions:
        return []
    if len(regions) == 1 or depth > 12:
        return [_make_leaf_zone(regions, zone_id=zone_prefix, body_h=body_h, page_w=page_w, is_fallback=(depth > 12))]

    x_gutters = _find_x_gutters(regions, body_h=body_h)
    if x_gutters:
        cut_xs = [(a + b) / 2.0 for a, b in x_gutters]
        cols: List[List[DetectedOCRRegion]] = [[] for _ in range(len(cut_xs) + 1)]
        for r in regions:
            idx = 0
            while idx < len(cut_xs) and r.cx >= cut_xs[idx]:
                idx += 1
            cols[idx].append(r)
        out: List[OCRLayoutZone] = []
        for ci, col in enumerate(cols):
            if col:
                out.extend(
                    _recursive_xy_partition(
                        col,
                        body_h=body_h,
                        page_w=page_w,
                        depth=depth + 1,
                        zone_prefix=f"{zone_prefix}.x{ci}",
                    )
                )
        return out

    zone_w = max(r.x2 for r in regions) - min(r.x1 for r in regions)
    y_cuts = _find_y_cuts(regions, body_h=body_h, min_gap_ratio=0.50)
    if y_cuts and zone_w >= 0.22 * page_w:
        best_y_cut = y_cuts[0][0]
        best_score = -1.0
        for cy_cut, gap_sz in y_cuts:
            top = [r for r in regions if r.cy < cy_cut]
            bot = [r for r in regions if r.cy >= cy_cut]
            if not top or not bot:
                continue
            top_x = _find_x_gutters(top, body_h=body_h)
            bot_x = _find_x_gutters(bot, body_h=body_h)
            unlocked_regions = (len(top) if top_x else 0) + (len(bot) if bot_x else 0)
            score = unlocked_regions * 10000.0 + (len(top_x) + len(bot_x)) * 500.0 + gap_sz
            if score > best_score:
                best_score = score
                best_y_cut = cy_cut
        top = [r for r in regions if r.cy < best_y_cut]
        bot = [r for r in regions if r.cy >= best_y_cut]
        if top and bot:
            return (
                _recursive_xy_partition(
                    top, body_h=body_h, page_w=page_w, depth=depth + 1, zone_prefix=f"{zone_prefix}.y0"
                )
                + _recursive_xy_partition(
                    bot, body_h=body_h, page_w=page_w, depth=depth + 1, zone_prefix=f"{zone_prefix}.y1"
                )
            )

    peel = _find_best_peel_gutter(regions, body_h=body_h)
    if peel is not None:
        _, bridging = peel
        b_sorted = sorted(bridging, key=lambda r: r.y1)
        b_bands: List[Tuple[float, float]] = [(b_sorted[0].y1, b_sorted[0].y2)]
        for br in b_sorted[1:]:
            if br.y1 <= b_bands[-1][1] + 0.5 * body_h:
                b_bands[-1] = (b_bands[-1][0], max(b_bands[-1][1], br.y2))
            else:
                b_bands.append((br.y1, br.y2))

        slices: List[Tuple[str, List[DetectedOCRRegion]]] = []
        cur_y = float("-inf")
        for by1, by2 in b_bands:
            above = [r for r in regions if cur_y <= r.cy < by1 - 1e-6]
            inside = [r for r in regions if (by1 - 1e-6) <= r.cy <= (by2 + 1e-6)]
            if above:
                slices.append(("open", above))
            if inside:
                slices.append(("peel", inside))
            cur_y = by2 + 1e-6
        below = [r for r in regions if r.cy > cur_y]
        if below:
            slices.append(("open", below))

        if len(slices) >= 2:
            out = []
            for si, (kind, s_regs) in enumerate(slices):
                if kind == "peel":
                    ztype = "headline_banner" if (si == 0 or si == len(slices) - 1) else "callout_inset"
                    out.append(
                        _make_leaf_zone(
                            s_regs,
                            zone_id=f"{zone_prefix}.p{si}",
                            body_h=body_h,
                            page_w=page_w,
                            zone_type_override=ztype,
                        )
                    )
                else:
                    out.extend(
                        _recursive_xy_partition(
                            s_regs,
                            body_h=body_h,
                            page_w=page_w,
                            depth=depth + 1,
                            zone_prefix=f"{zone_prefix}.s{si}",
                        )
                    )
            return out

    return [_make_leaf_zone(regions, zone_id=zone_prefix, body_h=body_h, page_w=page_w)]


def reconstruct_column_aware_text(
    regions: Sequence[DetectedOCRRegion],
    *,
    page_width_px: Optional[float] = None,
) -> ColumnLayoutReconstruction:
    """Reconstruct multi-column reading order while keeping raw & single-column outputs intact."""
    orig_ordered = sorted((r for r in regions if r.text.strip()), key=lambda r: r.orig_index)
    raw_lines = tuple(r.text for r in orig_ordered)
    raw_text = "\n".join(raw_lines)
    sc_grouped, sc_lines, sc_text, sc_indices, med_h = reconstruct_single_column_text(orig_ordered)

    if not orig_ordered:
        return ColumnLayoutReconstruction(
            scope_warning=_LAYOUT_SCOPE_WARNING,
            region_count=0,
            zone_count=0,
            fallback_zone_count=0,
            body_box_height_px=0.0,
            median_box_height_px=0.0,
            order_changed_vs_raw=False,
            order_changed_vs_single_col=False,
            raw_emission_lines=(),
            raw_emission_text="",
            single_column_lines=(),
            single_column_text="",
            column_aware_text="",
            zones=(),
            reordered_indices=(),
            single_column_reordered_indices=(),
            single_column_grouped_lines=(),
        )

    body_h = _robust_body_height(orig_ordered)
    page_w = float(page_width_px) if page_width_px else max(r.x2 for r in orig_ordered)
    zones = tuple(_recursive_xy_partition(orig_ordered, body_h=body_h, page_w=page_w))
    reordered_indices = tuple(r.orig_index for z in zones for r in z.regions)
    col_text = "\n\n".join(z.text for z in zones if z.text)
    orig_indices = tuple(r.orig_index for r in orig_ordered)

    return ColumnLayoutReconstruction(
        scope_warning=_LAYOUT_SCOPE_WARNING,
        region_count=len(orig_ordered),
        zone_count=len(zones),
        fallback_zone_count=sum(1 for z in zones if z.zone_type == "fallback_block"),
        body_box_height_px=round(body_h, 2),
        median_box_height_px=med_h,
        order_changed_vs_raw=(reordered_indices != orig_indices),
        order_changed_vs_single_col=(reordered_indices != sc_indices),
        raw_emission_lines=raw_lines,
        raw_emission_text=raw_text,
        single_column_lines=sc_lines,
        single_column_text=sc_text,
        column_aware_text=col_text,
        zones=zones,
        reordered_indices=reordered_indices,
        single_column_reordered_indices=sc_indices,
        single_column_grouped_lines=sc_grouped,
    )
