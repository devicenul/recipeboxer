"""Directed pairwise correlation evidence engine (WP-GA, G10).

Computes raw pairwise features and evaluates collection-relative likelihood ratios:
1. Pixel features: paper LAB distance, ruling kind/spacing match, ink hue distance, aspect ratio
2. Capture features: temporal gap (seconds, signed), natural-sort adjacency including direction
3. Physical pairing: show-through, mirrored wear, and outline contour IoU via
   recipeboxer.vision.physical_pairing (skipped when images are absent; outline weighted weakly)
4. Header score: sequential continuation and header progression heuristics
5. Content features: cross-references, sentence continuity, step progression via
   recipeboxer.correlation.content.content_features (WP-GB concurrent module; lazy import)
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import io
import math
import threading
from typing import Any, List, Optional, Protocol, Set, Union

import numpy as np
from PIL import Image

from recipeboxer.ingestion.capture import capture_gap_seconds
from recipeboxer.models.correlation import FeatureEvidence, PairEvidence
from recipeboxer.models.domain import VisualFingerprint
from recipeboxer.vision.heuristics import calculate_ruling_similarity, calculate_sequential_header_score


_GRAYSCALE_CACHE_MAXSIZE = 2048
_GRAYSCALE_CACHE: OrderedDict[str, bool] = OrderedDict()
_GRAYSCALE_CACHE_LOCK = threading.Lock()


def is_grayscale_image_bytes(raw_bytes: bytes) -> bool:
    """Fast, bounded-LRU check for whether raw image bytes represent a grayscale scan.

    Keyed by SHA-256 of ``raw_bytes``. Returns True if the image mode is inherently
    grayscale (``L``, ``LA``, ``1``) or if an RGB copy downsampled to ``<= 160px``
    has 95th-percentile max inter-channel difference ``<= 2.0``.
    """
    if not raw_bytes or not isinstance(raw_bytes, (bytes, bytearray)):
        return False

    key = hashlib.sha256(raw_bytes).hexdigest()
    with _GRAYSCALE_CACHE_LOCK:
        cached = _GRAYSCALE_CACHE.get(key)
        if cached is not None:
            _GRAYSCALE_CACHE.move_to_end(key)
            return cached

    result = False
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            if im.mode in ("L", "LA", "1"):
                result = True
            else:
                rgb = im.convert("RGB")
                if max(rgb.size) > 160:
                    resampling = getattr(Image, "Resampling", Image)
                    rgb.thumbnail((160, 160), resampling.BILINEAR)
                arr = np.asarray(rgb, dtype=np.int16)
                if arr.ndim == 3 and arr.shape[2] >= 3 and arr.size > 0:
                    r = arr[:, :, 0]
                    g = arr[:, :, 1]
                    b = arr[:, :, 2]
                    chroma = np.maximum(np.abs(r - g), np.maximum(np.abs(g - b), np.abs(r - b)))
                    result = bool(float(np.percentile(chroma, 95)) <= 2.0)
    except Exception:
        result = False

    with _GRAYSCALE_CACHE_LOCK:
        _GRAYSCALE_CACHE[key] = result
        _GRAYSCALE_CACHE.move_to_end(key)
        if len(_GRAYSCALE_CACHE) > _GRAYSCALE_CACHE_MAXSIZE:
            _GRAYSCALE_CACHE.popitem(last=False)

    return result


class ImageProvider(Protocol):
    """Protocol for retrieving raw card image bytes by card_id."""

    def get(self, card_id: str) -> bytes:
        ...


def _compute_paper_lab_distance(
    a: VisualFingerprint,
    b: VisualFingerprint,
    *,
    a_is_grayscale: bool = False,
    b_is_grayscale: bool = False,
) -> Optional[float]:
    """Computes Euclidean Delta E distance in CIE L*a*b* space.

    When exactly one face is grayscale (``a_is_grayscale ^ b_is_grayscale``),
    chromaticity ``(a*, b*)`` is unobservable on the grayscale face, so this
    returns luminance-only distance ``|L_a - L_b|``.
    """
    lab_a = None
    if a.pixel and a.pixel.paper_lab:
        lab_a = a.pixel.paper_lab
    elif a.paper_color and hasattr(a.paper_color, "lab_l"):
        lab_a = (float(a.paper_color.lab_l), float(a.paper_color.lab_a), float(a.paper_color.lab_b))

    lab_b = None
    if b.pixel and b.pixel.paper_lab:
        lab_b = b.pixel.paper_lab
    elif b.paper_color and hasattr(b.paper_color, "lab_l"):
        lab_b = (float(b.paper_color.lab_l), float(b.paper_color.lab_a), float(b.paper_color.lab_b))

    if lab_a is None or lab_b is None:
        return None

    if bool(a_is_grayscale) ^ bool(b_is_grayscale):
        return round(abs(float(lab_a[0]) - float(lab_b[0])), 4)

    delta_e = math.sqrt(sum((x - y) ** 2 for x, y in zip(lab_a, lab_b)))
    return round(delta_e, 4)


def _ruling_info_is_unruled(ruling_info: Any) -> bool:
    """Returns True when a PaperRulingInfo object indicates an unruled/blank face."""
    if ruling_info is None:
        return False
    if getattr(ruling_info, "has_ruling", None) is False:
        return True
    r_type_raw = getattr(ruling_info, "ruling_type", None)
    r_type = str(getattr(r_type_raw, "value", r_type_raw) or "").strip().upper()
    if r_type.startswith("PAPERRULINGTYPE."):
        r_type = r_type.split(".", 1)[1]
    return r_type in ("UNRULED_BLANK", "NONE", "BLANK", "")


def _compute_ruling_match(a: VisualFingerprint, b: VisualFingerprint) -> Optional[float]:
    """Computes ruling kind and line spacing match score in [0.0, 1.0].

    Returns None (uninformative/neutral) for the common index-card case where a
    ruled front is paired with an unruled back face.
    """
    a_is_front = getattr(a, "looks_like_back", False) is not True
    role_b_obj = getattr(b, "role", None)
    role_b_str = str(getattr(role_b_obj, "value", role_b_obj) or "").upper()
    b_is_back = (
        getattr(b, "looks_like_back", False) is True
        or "CONTINUATION" in role_b_str
        or "BACK" in role_b_str
    )

    if a.pixel and b.pixel:
        kind_a = a.pixel.ruling_kind
        kind_b = b.pixel.ruling_kind
        if kind_a is not None and kind_b is not None:
            if kind_a != kind_b:
                if a_is_front and b_is_back and kind_a != "none" and kind_b == "none":
                    return None
                return 0.0
            if kind_a == "none":
                return 1.0
            sp_a = a.pixel.ruling_spacing_px
            sp_b = b.pixel.ruling_spacing_px
            if sp_a is not None and sp_b is not None:
                diff = abs(sp_a - sp_b)
                return round(max(0.0, 1.0 - diff / 15.0), 4)
            return 0.90

    if a.ruling and b.ruling:
        a_has_ruling = not _ruling_info_is_unruled(a.ruling)
        b_is_unruled = _ruling_info_is_unruled(b.ruling)
        if a_is_front and b_is_back and a_has_ruling and b_is_unruled:
            return None
        return calculate_ruling_similarity(a.ruling, b.ruling)

    return None


def _compute_ink_hue_distance(a: VisualFingerprint, b: VisualFingerprint) -> Optional[float]:
    """Computes circular minimum hue distance in degrees [0.0, 180.0]."""
    hues_a = a.pixel.ink_hues if (a.pixel and a.pixel.ink_hues) else []
    hues_b = b.pixel.ink_hues if (b.pixel and b.pixel.ink_hues) else []

    if a.pixel and b.pixel:
        # Both uncolored/achromatic (e.g. black ink or graphite)
        if len(hues_a) == 0 and len(hues_b) == 0:
            return 0.0
        # One colored, one achromatic
        if len(hues_a) == 0 or len(hues_b) == 0:
            return 180.0

        min_circ = 180.0
        for ha in hues_a:
            for hb in hues_b:
                diff = abs(ha - hb) % 360.0
                circ = min(diff, 360.0 - diff)
                if circ < min_circ:
                    min_circ = circ
        return round(min_circ, 4)

    return None


def _compute_aspect_ratio_diff(a: VisualFingerprint, b: VisualFingerprint) -> Optional[float]:
    """Computes absolute difference in physical card aspect ratio."""
    if a.pixel and b.pixel:
        ar_a = a.pixel.aspect_ratio
        ar_b = b.pixel.aspect_ratio
        if ar_a and ar_b:
            return round(abs(ar_a - ar_b), 4)
    return None


def _compute_capture_gap(a: VisualFingerprint, b: VisualFingerprint) -> Optional[float]:
    """Computes signed capture time gap (t_b - t_a) in seconds when both cards have EXIF timestamps."""
    meta_a = a.capture if a.capture else None
    meta_b = b.capture if b.capture else None
    if not meta_a or not meta_b:
        return None
    if getattr(meta_a, "source", None) != "exif" or getattr(meta_b, "source", None) != "exif":
        return None
    return capture_gap_seconds(meta_a, meta_b, signed=True)


def _compute_sort_adjacency(a: VisualFingerprint, b: VisualFingerprint) -> Optional[float]:
    """Computes natural-sort index adjacency including direction (idx_b - idx_a)."""
    meta_a = a.capture if a.capture else None
    meta_b = b.capture if b.capture else None
    if meta_a and meta_b:
        idx_a = getattr(meta_a, "natural_sort_index", None)
        idx_b = getattr(meta_b, "natural_sort_index", None)
        if idx_a is not None and idx_b is not None:
            return float(idx_b - idx_a)
    return None


def compute_raw_features(
    a: VisualFingerprint,
    b: VisualFingerprint,
    *,
    images: Optional[ImageProvider] = None,
    deck_idf: Optional[dict] = None,
    grayscale_ids: Optional[Set[str]] = None,
) -> List[FeatureEvidence]:
    """Extracts raw pairwise features between candidate preceding card A and card B.

    Args:
        a: Preceding card visual fingerprint.
        b: Succeeding card visual fingerprint.
        images: Optional image provider for physical wear/bleed-through analysis.
        deck_idf: Optional collection-relative token IDF weights.
        grayscale_ids: Optional precomputed set of card_ids whose scans are grayscale.

    Returns:
        List of FeatureEvidence instances with populated `raw` and `log_lr=None`.
    """
    features: List[FeatureEvidence] = []

    bytes_a: Optional[bytes] = None
    bytes_b: Optional[bytes] = None
    if images is not None:
        try:
            bytes_a = images.get(a.card_id)
        except Exception:
            bytes_a = None
        try:
            bytes_b = images.get(b.card_id)
        except Exception:
            bytes_b = None

    if grayscale_ids is not None:
        a_gray = getattr(a, "card_id", None) in grayscale_ids
        b_gray = getattr(b, "card_id", None) in grayscale_ids
    elif images is not None:
        a_gray = is_grayscale_image_bytes(bytes_a) if bytes_a else False
        b_gray = is_grayscale_image_bytes(bytes_b) if bytes_b else False
    else:
        a_gray = False
        b_gray = False

    # 1. Pixel substrate features
    features.append(FeatureEvidence(
        name="paper_lab",
        raw=_compute_paper_lab_distance(
            a,
            b,
            a_is_grayscale=a_gray,
            b_is_grayscale=b_gray,
        ),
        weight=1.0,
        note=(
            "paper LAB luminance-only distance |L_a - L_b| (mixed color/grayscale)"
            if (a_gray ^ b_gray)
            else "paper LAB Euclidean distance Delta E"
        ),
    ))
    features.append(FeatureEvidence(
        name="ruling",
        raw=_compute_ruling_match(a, b),
        weight=1.0,
        note="ruling kind and spacing match [0, 1]",
    ))
    features.append(FeatureEvidence(
        name="ink_hue",
        raw=_compute_ink_hue_distance(a, b),
        weight=1.0,
        note="ink hue circular distance in degrees [0, 180]",
    ))
    features.append(FeatureEvidence(
        name="aspect_ratio",
        raw=_compute_aspect_ratio_diff(a, b),
        weight=1.0,
        note="aspect ratio absolute difference",
    ))

    # 2. Capture metadata features
    features.append(FeatureEvidence(
        name="capture_gap",
        raw=_compute_capture_gap(a, b),
        weight=1.0,
        note="capture time gap in seconds (signed b - a)",
    ))
    features.append(FeatureEvidence(
        name="sort_adjacency",
        raw=_compute_sort_adjacency(a, b),
        weight=1.0,
        note="natural-sort index delta (idx_b - idx_a)",
    ))

    # 3. Physical pairing features (show-through, mirrored wear, outline contour)
    raw_show_through: Optional[float] = None
    raw_mirrored_wear: Optional[float] = None
    raw_outline: Optional[float] = None

    if bytes_a and bytes_b:
        try:
            from recipeboxer.vision.physical_pairing import (
                mirrored_wear_score,
                outline_match_score,
                show_through_score,
            )
            raw_show_through = show_through_score(bytes_a, bytes_b)
            raw_mirrored_wear = mirrored_wear_score(bytes_a, bytes_b)
            raw_outline = outline_match_score(bytes_a, bytes_b)
        except Exception:
            pass

    features.append(FeatureEvidence(
        name="show_through",
        raw=raw_show_through,
        weight=1.0,
        note="mirrored reverse-side ghost text residue correlation",
    ))
    features.append(FeatureEvidence(
        name="mirrored_wear",
        raw=raw_mirrored_wear,
        weight=1.0,
        note="mirrored stain and physical edge damage alignment",
    ))
    # Outline treated as weak: synthetic AUC of 1.0 is likely a generator artifact
    features.append(FeatureEvidence(
        name="outline",
        raw=raw_outline,
        weight=0.2,
        note="card border silhouette contour IoU (weak weight)",
    ))

    # 4. Header heuristics score
    raw_header = calculate_sequential_header_score(a, b)
    features.append(FeatureEvidence(
        name="header_score",
        raw=raw_header,
        weight=1.0,
        note="sequential header and narrative continuation heuristics",
    ))

    # 5. Content features via WP-GB (lazy import with graceful fallback)
    try:
        from recipeboxer.correlation.content import content_features
        c_feats = content_features(a, b, deck_idf=deck_idf)
        for cf in c_feats:
            features.append(FeatureEvidence(
                name=cf.name,
                raw=cf.raw,
                weight=getattr(cf, "weight", 1.0),
                note=getattr(cf, "note", "content continuity feature"),
            ))
    except (ImportError, AttributeError):
        pass

    return features


def pair_evidence(
    a: VisualFingerprint,
    b: VisualFingerprint,
    background: Any,
    *,
    images: Optional[ImageProvider] = None,
    grayscale_ids: Optional[Set[str]] = None,
) -> PairEvidence:
    """Computes directed pairwise correlation evidence between card A and card B.

    Hypothesis: Card A directly precedes Card B (A -> B).

    Args:
        a: Preceding candidate card.
        b: Succeeding candidate card.
        background: DeckBackground model fitted on this collection.
        images: Optional image provider for physical show-through and wear extraction.
        grayscale_ids: Optional precomputed set of card_ids whose scans are grayscale.

    Returns:
        PairEvidence model with total_log_lr and collection-relative feature log_lrs.
    """
    card_id_a = getattr(a, "card_id", str(a))
    card_id_b = getattr(b, "card_id", str(b))

    deck_idf = getattr(background, "deck_idf", None) if background is not None else None
    raw_kwargs: dict[str, Any] = {"images": images}
    if deck_idf:
        raw_kwargs["deck_idf"] = deck_idf
    if grayscale_ids is not None:
        raw_kwargs["grayscale_ids"] = grayscale_ids

    while True:
        try:
            raw_features = compute_raw_features(a, b, **raw_kwargs)
            break
        except TypeError as exc:
            msg = str(exc)
            if "grayscale_ids" in msg and "grayscale_ids" in raw_kwargs:
                raw_kwargs.pop("grayscale_ids")
            elif "deck_idf" in msg and "deck_idf" in raw_kwargs:
                raw_kwargs.pop("deck_idf")
            else:
                raise

    evaluated_features: List[FeatureEvidence] = []
    content_evidence_used = False

    for feat in raw_features:
        log_lr = None
        if feat.raw is not None and background is not None:
            # Check if background supports card-level context
            log_lr = background.log_lr(feat.name, feat.raw, fp_a=a, fp_b=b)

        evaluated_features.append(FeatureEvidence(
            name=feat.name,
            raw=feat.raw,
            log_lr=log_lr,
            weight=feat.weight,
            note=feat.note,
        ))

        # Check if content features provided evidence
        if feat.name.startswith("content_") or feat.name in (
            "sentence_continuity",
            "step_continuity",
            "title_position",
            "embedding_sim",
            "ocr_cue",
        ):
            if feat.raw is not None:
                content_evidence_used = True

    total_log_lr = sum(
        f.weight * f.log_lr for f in evaluated_features if f.log_lr is not None
    )

    return PairEvidence(
        a=card_id_a,
        b=card_id_b,
        features=evaluated_features,
        total_log_lr=round(total_log_lr, 4),
        p_link=None,
        content_evidence_used=content_evidence_used,
    )
