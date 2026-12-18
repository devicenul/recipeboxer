"""Shared image cropping and multi-recipe region helpers for RecipeBoxer exporters.

Reads ``recipe.card_regions`` defensively (supporting both Pydantic/object attributes
and plain dict entries) so exporters operate seamlessly on single-card and
multi-recipe split outputs.
"""

from __future__ import annotations

import io
import logging
import math
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# Formats Pillow can re-encode directly when preserving input format
_PRESERVED_FORMATS = {"JPEG", "PNG", "WEBP"}


def _region_attr(region: Any, key: str, default: Any = None) -> Any:
    """Reads a field from a CardRegion-like object or dict defensively."""
    if region is None:
        return default
    if isinstance(region, dict):
        return region.get(key, default)
    return getattr(region, key, default)


def get_region_bbox(region: Any) -> Optional[Tuple[float, float, float, float]]:
    """Extracts and validates a normalized ``(ymin, xmin, ymax, xmax)`` bbox from a region."""
    raw_bbox = _region_attr(region, "bbox")
    if not isinstance(raw_bbox, (tuple, list)) or len(raw_bbox) != 4:
        return None
    try:
        coords = tuple(float(v) for v in raw_bbox)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in coords):
        return None
    ymin, xmin, ymax, xmax = coords
    ymin = max(0.0, min(1.0, ymin))
    xmin = max(0.0, min(1.0, xmin))
    ymax = max(0.0, min(1.0, ymax))
    xmax = max(0.0, min(1.0, xmax))
    if ymin >= ymax or xmin >= xmax:
        return None
    return (ymin, xmin, ymax, xmax)


def bbox_to_key(
    bbox: Optional[Tuple[float, float, float, float]],
) -> Optional[Tuple[float, float, float, float]]:
    """Converts a bbox into a canonical hashable tuple key for exporter deduplication."""
    if bbox is None:
        return None
    return tuple(round(float(v), 6) for v in bbox)  # type: ignore[return-value]


def get_region_for_card(recipe: Any, card_id: str) -> Optional[Any]:
    """Returns the first ``card_regions`` entry matching ``card_id``, if any."""
    regions = getattr(recipe, "card_regions", None) or []
    for region in regions:
        if _region_attr(region, "parent_card_id") == card_id:
            return region
    return None


def format_region_caption(card_id: str, region: Any) -> str:
    """Formats a human-readable caption describing a cropped region of a card."""
    label = _region_attr(region, "label")
    if isinstance(label, str) and label.strip():
        return f"Excerpt from {card_id} ({label.strip()})"
    region_id = _region_attr(region, "region_id")
    if isinstance(region_id, str) and region_id.strip():
        return f"Excerpt from {card_id} [{region_id.strip()}]"
    return f"Excerpt from {card_id}"


def region_to_metadata_dict(region: Any) -> Dict[str, Any]:
    """Serializes a region object or dict into a clean YAML/JSON-safe dictionary."""
    entry: Dict[str, Any] = {}
    region_id = _region_attr(region, "region_id")
    parent_card_id = _region_attr(region, "parent_card_id")
    bbox = get_region_bbox(region)
    label = _region_attr(region, "label")
    role = _region_attr(region, "role")

    if region_id is not None:
        entry["region_id"] = str(region_id)
    if parent_card_id is not None:
        entry["parent_card_id"] = str(parent_card_id)
    if bbox is not None:
        entry["bbox"] = [float(v) for v in bbox]
    if label is not None:
        entry["label"] = str(label)
    if role is not None:
        entry["role"] = str(role)
    return entry


def crop_image_bytes_to_bbox(
    img_bytes: bytes,
    bbox: Tuple[float, float, float, float],
    padding_frac: float = 0.025,
) -> bytes:
    """Crops encoded image bytes to a normalized ``(ymin, xmin, ymax, xmax)`` bbox.

    Safely clamps coordinates to ``[0.0, 1.0]`` with optional padding and returns
    ``img_bytes`` unchanged if ``bbox`` is invalid/degenerate or the image cannot be decoded.
    """
    if not img_bytes:
        return img_bytes

    validated = get_region_bbox({"bbox": bbox})
    if validated is None:
        return img_bytes

    ymin, xmin, ymax, xmax = validated
    pad = max(0.0, float(padding_frac)) if math.isfinite(float(padding_frac)) else 0.0
    y0_n = max(0.0, ymin - pad)
    x0_n = max(0.0, xmin - pad)
    y1_n = min(1.0, ymax + pad)
    x1_n = min(1.0, xmax + pad)

    try:
        with Image.open(io.BytesIO(img_bytes)) as raw_img:
            orig_format = (raw_img.format or "JPEG").upper()
            img = ImageOps.exif_transpose(raw_img)
            w, h = img.size
            if w <= 0 or h <= 0:
                return img_bytes

            left = max(0, min(w - 1, int(math.floor(x0_n * w))))
            top = max(0, min(h - 1, int(math.floor(y0_n * h))))
            right = max(left + 1, min(w, int(math.ceil(x1_n * w))))
            bottom = max(top + 1, min(h, int(math.ceil(y1_n * h))))

            if left == 0 and top == 0 and right == w and bottom == h:
                return img_bytes

            cropped = img.crop((left, top, right, bottom))
            out_format = orig_format if orig_format in _PRESERVED_FORMATS else "JPEG"
            if out_format == "JPEG" and cropped.mode not in ("RGB", "L"):
                cropped = cropped.convert("RGB")

            buf = io.BytesIO()
            save_kwargs: Dict[str, Any] = {}
            if out_format == "JPEG":
                save_kwargs["quality"] = 90
            cropped.save(buf, format=out_format, **save_kwargs)
            return buf.getvalue()
    except Exception as exc:
        logger.debug(f"Could not crop image bytes to bbox {bbox}: {exc}")
        return img_bytes
