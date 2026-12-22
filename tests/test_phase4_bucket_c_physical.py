"""Phase 4 Bucket C Track 1 unit tests: physical/substrate evidence & screening recall.

Tests:
1. Grayscale detection helper (`is_grayscale_image_bytes`) across PIL modes and RGB chroma.
2. Grayscale-aware `paper_lab` distance: mixed color/grayscale uses luminance-only |L_a - L_b|
   (preventing false `physical_conflict`), while color-white vs color-yellow uses full 3D Delta E.
3. Ruled-front -> unruled-back neutrality in `_compute_ruling_match`, preserving 0.0 mismatch
   for ruled-front -> unruled-front and lined -> grid.
4. `ranked_candidates` grayscale prefilter awareness and physical `show_through` pool &
   adaptive-k retention for a color-front / grayscale-back pair with zero lexical overlap.
"""

from __future__ import annotations

import io
import math
from datetime import datetime, timezone
from typing import Dict, List, Tuple

import numpy as np
import pytest
from PIL import Image, ImageDraw

from recipeboxer.correlation.background import DeckBackground
from recipeboxer.correlation.evidence import (
    _compute_paper_lab_distance,
    _compute_ruling_match,
    compute_raw_features,
    is_grayscale_image_bytes,
    pair_evidence,
)
from recipeboxer.correlation.guards import physical_conflict
from recipeboxer.correlation.linkmodel import RANK_FEATURES, LogisticModel
from recipeboxer.correlation.ranking import ranked_candidates
from recipeboxer.models.domain import (
    BoundaryText,
    CardRole,
    PaperRulingInfo,
    PaperRulingType,
    VisualFingerprint,
)
from recipeboxer.models.features import CaptureMeta, PixelFeatures
from recipeboxer.vision.physical_pairing import clear_physical_pairing_cache, show_through_score


class _DictImageProvider:
    def __init__(self, data: Dict[str, bytes]) -> None:
        self._data = data

    def get(self, card_id: str) -> bytes:
        return self._data.get(card_id, b"")


def _encode_image(im: Image.Image, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        im.save(buf, format="JPEG", quality=92)
    else:
        im.save(buf, format=fmt)
    return buf.getvalue()


def _make_fp(
    card_id: str,
    *,
    paper_lab: Tuple[float, float, float] = (88.0, 2.0, 22.0),
    ruling_kind: str | None = "lined",
    ruling_spacing_px: float | None = 26.0,
    include_pixel: bool = True,
    ruling_info: PaperRulingInfo | None = None,
    looks_like_back: bool | None = False,
    role: CardRole = CardRole.SEQUENCE_START,
    title: str | None = None,
    first_lines: List[str] | None = None,
    last_lines: List[str] | None = None,
    has_ingredients: bool = False,
    has_directions: bool = False,
    natural_sort_index: int = 0,
) -> VisualFingerprint:
    px = (
        PixelFeatures(
            paper_lab=paper_lab,
            ruling_kind=ruling_kind,
            ruling_spacing_px=ruling_spacing_px,
            ink_hues=[220.0],
            aspect_ratio=1.5,
        )
        if include_pixel
        else None
    )
    return VisualFingerprint(
        card_id=card_id,
        image_path=f"/synthetic/{card_id}.png",
        sha256_hash=f"{card_id}".ljust(64, "0")[:64],
        role=role,
        ruling=ruling_info or PaperRulingInfo(),
        visible_title=title,
        first_lines=first_lines or [],
        last_lines=last_lines or [],
        has_ingredients=has_ingredients,
        has_directions=has_directions,
        looks_like_back=looks_like_back,
        boundary_text=BoundaryText(
            first_line=(first_lines[0] if first_lines else ""),
            last_line=(last_lines[-1] if last_lines else ""),
        ),
        pixel=px,
        capture=CaptureMeta(
            taken_at=datetime(2026, 1, 1, 12, 0, natural_sort_index % 60, tzinfo=timezone.utc),
            subsec=0,
            natural_sort_index=natural_sort_index,
            source="mtime",
        ),
    )


def _make_bleed_through_pair() -> Tuple[bytes, bytes]:
    """Synthesizes a color cream front and a grayscale back with mirrored ghost bleed-through."""
    w, h = 240, 160

    # Front: aged cream color card with strong dark ink blocks in asymmetric pattern
    front_arr = np.zeros((h, w, 3), dtype=np.uint8)
    front_arr[:, :, 0] = 244
    front_arr[:, :, 1] = 234
    front_arr[:, :, 2] = 196

    ink_mask = np.zeros((h, w), dtype=bool)
    for y0, x0, x1 in [
        (22, 18, 170),
        (36, 18, 120),
        (54, 24, 210),
        (72, 24, 155),
        (92, 20, 195),
        (114, 30, 130),
        (132, 22, 175),
    ]:
        ink_mask[y0 : y0 + 6, x0:x1] = True
        # Add irregular character-like notches so spatial correlation has a sharp peak
        for xx in range(x0, x1, 14):
            ink_mask[y0 : y0 + 6, xx : min(x1, xx + 4)] = False

    front_arr[ink_mask] = (32, 30, 28)
    front_bytes = _encode_image(Image.fromarray(front_arr, mode="RGB"), fmt="JPEG")

    # Back: genuinely grayscale (mode "L") with faint horizontally-mirrored ghost residue
    # of front's ink plus minimal distinct back-side ink in an unoccupied corner.
    back_gray = np.full((h, w), 226.0, dtype=np.float32)
    mirrored_front = np.fliplr(ink_mask)
    back_gray[mirrored_front] -= 16.0  # faint bleed-through residue (below primary ink threshold)
    # Small primary ink note at bottom-right of back face
    back_gray[136:142, 175:225] = 40.0
    back_im = Image.fromarray(np.clip(back_gray, 0, 255).astype(np.uint8), mode="L")
    back_bytes = _encode_image(back_im, fmt="PNG")

    return front_bytes, back_bytes


def _make_distractor_color_card(seed: int) -> bytes:
    """Synthesizes an unrelated color cream card with distinct random ink strokes."""
    rng = np.random.default_rng(seed)
    w, h = 240, 160
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[:, :, 0] = 244
    arr[:, :, 1] = 234
    arr[:, :, 2] = 196
    for _ in range(10):
        y = int(rng.integers(15, h - 20))
        x = int(rng.integers(15, w - 70))
        ln = int(rng.integers(25, 65))
        arr[y : y + 5, x : x + ln] = (35, 35, 45)
    return _encode_image(Image.fromarray(arr, mode="RGB"), fmt="JPEG")


# ============================================================================
# 1. Grayscale Detection Helper
# ============================================================================


def test_is_grayscale_image_bytes_modes_and_rgb_chroma() -> None:
    gray_l = _encode_image(Image.new("L", (240, 160), 210), fmt="PNG")
    gray_la = _encode_image(Image.new("LA", (240, 160), (210, 255)), fmt="PNG")
    gray_1 = _encode_image(Image.new("1", (240, 160), 1), fmt="PNG")

    # Achromatic RGB scan (channels identical, saved as JPEG)
    rgb_achrom = Image.new("RGB", (320, 200), (225, 225, 225))
    draw = ImageDraw.Draw(rgb_achrom)
    draw.rectangle([20, 20, 280, 40], fill=(40, 40, 40))
    rgb_achrom_bytes = _encode_image(rgb_achrom, fmt="JPEG")

    # Aged cream color scan
    color_cream_bytes = _encode_image(Image.new("RGB", (320, 200), (245, 236, 198)), fmt="JPEG")

    # Color white card with warm tint / chromatic ink (> 2 channel delta)
    color_white = Image.new("RGB", (320, 200), (250, 248, 242))
    color_white_bytes = _encode_image(color_white, fmt="JPEG")

    assert is_grayscale_image_bytes(gray_l) is True
    assert is_grayscale_image_bytes(gray_la) is True
    assert is_grayscale_image_bytes(gray_1) is True
    assert is_grayscale_image_bytes(rgb_achrom_bytes) is True
    assert is_grayscale_image_bytes(color_cream_bytes) is False
    assert is_grayscale_image_bytes(color_white_bytes) is False

    # Repeated call hits LRU cleanly and returns identical value
    assert is_grayscale_image_bytes(gray_l) is True
    assert is_grayscale_image_bytes(color_cream_bytes) is False

    # Empty / malformed bytes fail safely
    assert is_grayscale_image_bytes(b"") is False
    assert is_grayscale_image_bytes(b"not-a-valid-image") is False


# ============================================================================
# 2. Grayscale-Aware paper_lab Distance
# ============================================================================


def test_paper_lab_color_front_vs_grayscale_back_and_color_white_vs_yellow() -> None:
    color_cream_front = _make_fp(
        "c_front",
        paper_lab=(88.0, 2.0, 22.0),
        looks_like_back=False,
        role=CardRole.SEQUENCE_START,
        natural_sort_index=0,
    )
    gray_back = _make_fp(
        "c_gray_back",
        paper_lab=(86.5, 0.0, 0.0),
        looks_like_back=True,
        role=CardRole.SEQUENCE_CONTINUATION,
        natural_sort_index=1,
    )
    color_white = _make_fp(
        "c_white",
        paper_lab=(95.0, 0.0, 1.0),
        looks_like_back=False,
        role=CardRole.STANDALONE,
        natural_sort_index=2,
    )
    color_yellow = _make_fp(
        "c_yellow",
        paper_lab=(93.0, -2.0, 25.0),
        looks_like_back=False,
        role=CardRole.STANDALONE,
        natural_sort_index=3,
    )

    # Direct helper check: mixed color/grayscale uses luminance-only |L_a - L_b|
    dist_mixed = _compute_paper_lab_distance(
        color_cream_front,
        gray_back,
        a_is_grayscale=False,
        b_is_grayscale=True,
    )
    assert dist_mixed == pytest.approx(1.5, abs=1e-4)

    # Direct helper check: both color keeps full 3D CIELAB Delta E
    expected_3d = math.sqrt((95.0 - 93.0) ** 2 + (0.0 - (-2.0)) ** 2 + (1.0 - 25.0) ** 2)
    dist_color_pair = _compute_paper_lab_distance(
        color_white,
        color_yellow,
        a_is_grayscale=False,
        b_is_grayscale=False,
    )
    assert dist_color_pair == pytest.approx(expected_3d, abs=1e-3)
    assert dist_color_pair > 20.0

    # End-to-end DeckBackground + pair_evidence + physical_conflict check
    deck = [
        _make_fp(
            f"cream_{i:02d}",
            paper_lab=(88.0 + (i % 2) * 0.4, 2.0, 22.0),
            natural_sort_index=10 + i,
        )
        for i in range(10)
    ] + [color_cream_front, gray_back, color_white, color_yellow]
    bg = DeckBackground.fit(deck)

    cream_bytes = _encode_image(Image.new("RGB", (240, 160), (245, 236, 198)), fmt="JPEG")
    gray_bytes = _encode_image(Image.new("L", (240, 160), 220), fmt="PNG")
    white_color_bytes = _encode_image(Image.new("RGB", (240, 160), (250, 248, 242)), fmt="JPEG")
    yellow_color_bytes = _encode_image(Image.new("RGB", (240, 160), (248, 238, 175)), fmt="JPEG")

    provider = _DictImageProvider({
        "c_front": cream_bytes,
        "c_gray_back": gray_bytes,
        "c_white": white_color_bytes,
        "c_yellow": yellow_color_bytes,
    })

    # Color-front vs grayscale-back via images: luminance-only distance -> NO physical_conflict
    ev_mixed_via_images = pair_evidence(color_cream_front, gray_back, bg, images=provider)
    pl_mixed = next(f for f in ev_mixed_via_images.features if f.name == "paper_lab")
    assert pl_mixed.raw == pytest.approx(1.5, abs=1e-4)
    assert physical_conflict(ev_mixed_via_images) is False

    # Same via explicit grayscale_ids (with images=None, matching Step 1 prefilter)
    ev_mixed_via_ids = pair_evidence(
        color_cream_front,
        gray_back,
        bg,
        images=None,
        grayscale_ids={"c_gray_back"},
    )
    pl_mixed_ids = next(f for f in ev_mixed_via_ids.features if f.name == "paper_lab")
    assert pl_mixed_ids.raw == pytest.approx(1.5, abs=1e-4)
    assert physical_conflict(ev_mixed_via_ids) is False

    # Color-white vs color-yellow via images: full 3D Delta E preserved!
    ev_color_mismatch = pair_evidence(color_white, color_yellow, bg, images=provider)
    pl_mismatch = next(f for f in ev_color_mismatch.features if f.name == "paper_lab")
    assert pl_mismatch.raw == pytest.approx(expected_3d, abs=1e-3)
    assert pl_mismatch.log_lr is not None and pl_mismatch.log_lr < -2.0


# ============================================================================
# 3. Ruled-Front -> Unruled-Back Neutrality
# ============================================================================


def test_ruling_match_ruled_front_to_unruled_back_neutral_and_mismatches_preserved() -> None:
    ruled_front = _make_fp(
        "rf",
        ruling_kind="lined",
        looks_like_back=False,
        role=CardRole.SEQUENCE_START,
    )
    unruled_back_flag = _make_fp(
        "ub_flag",
        ruling_kind="none",
        ruling_spacing_px=None,
        looks_like_back=True,
        role=CardRole.UNKNOWN,
    )
    unruled_back_role = _make_fp(
        "ub_role",
        ruling_kind="none",
        ruling_spacing_px=None,
        looks_like_back=False,
        role=CardRole.SEQUENCE_CONTINUATION,
    )
    unruled_front = _make_fp(
        "uf",
        ruling_kind="none",
        ruling_spacing_px=None,
        looks_like_back=False,
        role=CardRole.SEQUENCE_START,
    )
    grid_back = _make_fp(
        "gb",
        ruling_kind="grid",
        looks_like_back=True,
        role=CardRole.SEQUENCE_CONTINUATION,
    )
    grid_front = _make_fp(
        "gf",
        ruling_kind="grid",
        looks_like_back=False,
        role=CardRole.SEQUENCE_START,
    )

    # Ruled front -> unruled back returns None (neutral)
    assert _compute_ruling_match(ruled_front, unruled_back_flag) is None
    assert _compute_ruling_match(ruled_front, unruled_back_role) is None

    # Mismatches still return 0.0
    assert _compute_ruling_match(ruled_front, unruled_front) == 0.0
    assert _compute_ruling_match(ruled_front, grid_back) == 0.0
    assert _compute_ruling_match(ruled_front, grid_front) == 0.0

    # PaperRulingInfo fallback (no pixel features)
    rf_meta = _make_fp(
        "rf_meta",
        include_pixel=False,
        ruling_info=PaperRulingInfo(has_ruling=True, ruling_type=PaperRulingType.STANDARD_RULED_BLUE),
        looks_like_back=False,
        role=CardRole.SEQUENCE_START,
    )
    ub_meta = _make_fp(
        "ub_meta",
        include_pixel=False,
        ruling_info=PaperRulingInfo(has_ruling=False, ruling_type=PaperRulingType.UNRULED_BLANK),
        looks_like_back=True,
        role=CardRole.SEQUENCE_CONTINUATION,
    )
    uf_meta = _make_fp(
        "uf_meta",
        include_pixel=False,
        ruling_info=PaperRulingInfo(has_ruling=False, ruling_type=PaperRulingType.NONE),
        looks_like_back=False,
        role=CardRole.STANDALONE,
    )
    assert _compute_ruling_match(rf_meta, ub_meta) is None
    assert _compute_ruling_match(rf_meta, uf_meta) == 0.0

    # Confirm compute_raw_features emits raw=None for ruled-front -> unruled-back
    feats = {f.name: f for f in compute_raw_features(ruled_front, unruled_back_flag)}
    assert feats["ruling"].raw is None


# ============================================================================
# 4. ranked_candidates: Grayscale Prefilter + Show-Through Retention
# ============================================================================


def test_ranked_candidates_retains_color_front_grayscale_back_with_show_through_and_zero_lexical() -> None:
    clear_physical_pairing_cache()
    front_bytes, back_bytes = _make_bleed_through_pair()

    # Verify the synthetic pair genuinely produces show_through >= 0.12
    st_val = show_through_score(front_bytes, back_bytes)
    assert st_val is not None and st_val >= 0.12, f"Expected synthetic show_through >= 0.12, got {st_val}"

    anchor = _make_fp(
        "card_anchor",
        paper_lab=(88.0, 2.5, 22.0),
        ruling_kind="lined",
        looks_like_back=False,
        role=CardRole.SEQUENCE_START,
        title="Amber Spice Loaf",
        first_lines=["Amber Spice Loaf", "2 cups flour"],
        last_lines=["Fold gently until combined."],
        has_ingredients=True,
        has_directions=True,
        natural_sort_index=0,
    )
    gray_back = _make_fp(
        "card_back_gray",
        paper_lab=(87.0, 0.0, 0.0),
        ruling_kind="none",
        ruling_spacing_px=None,
        looks_like_back=True,
        role=CardRole.SEQUENCE_CONTINUATION,
        title=None,
        first_lines=["Serve chilled."],
        last_lines=["Keep covered."],
        has_ingredients=False,
        has_directions=False,
        natural_sort_index=14,  # Far from anchor in capture order
    )

    distractors: List[VisualFingerprint] = []
    img_map: Dict[str, bytes] = {
        anchor.card_id: front_bytes,
        gray_back.card_id: back_bytes,
    }
    for i in range(1, 14):
        cid = f"card_dist_{i:02d}"
        distractors.append(
            _make_fp(
                cid,
                paper_lab=(88.0, 2.4, 21.8),
                ruling_kind="lined",
                looks_like_back=False,
                role=CardRole.SEQUENCE_CONTINUATION,
                title=None,
                first_lines=[f"Step {i}: Stir mixture well."],
                last_lines=[f"Cool for {i + 5} minutes."],
                has_ingredients=False,
                has_directions=True,
                natural_sort_index=i,
            )
        )
        img_map[cid] = _make_distractor_color_card(seed=100 + i)

    fps = [anchor] + distractors + [gray_back]
    bg = DeckBackground.fit(fps)
    provider = _DictImageProvider(img_map)

    # Model intentionally ranks dir_only distractors above the zero-lexical back card,
    # and strongly penalizes paper_lab mismatch, so ONLY grayscale awareness + show_through
    # pool/retention brings card_back_gray into candidates[anchor].
    coef = np.zeros(len(RANK_FEATURES), dtype=float)
    coef[RANK_FEATURES.index("llr_paper_lab")] = 2.0
    coef[RANK_FEATURES.index("b_dir_only")] = 3.0
    coef[RANK_FEATURES.index("b_no_recipe")] = -2.5
    model = LogisticModel(RANK_FEATURES, coef=coef, intercept=-1.5)

    screening = ranked_candidates(
        fps,
        bg,
        model,
        model,
        images=provider,
        pool_m=3,
        k_min=2,
        k_max=4,
        p_keep=0.02,
    )

    cand_ids = [ev.b for ev in screening.candidates[anchor.card_id]]
    assert gray_back.card_id in cand_ids, (
        f"Expected grayscale back with show_through={st_val} in anchor candidates, got {cand_ids}"
    )

    ev_ab = screening.evidence[(anchor.card_id, gray_back.card_id)]
    feats = {f.name: f for f in ev_ab.features}
    assert feats["paper_lab"].raw == pytest.approx(1.0, abs=1e-4)
    assert physical_conflict(ev_ab) is False
    assert feats["ruling"].raw is None
    assert feats["show_through"].raw is not None and feats["show_through"].raw >= 0.12

    # Permutation invariance: reversing fps retains the same candidate set for anchor
    rev_fps = list(reversed(fps))
    screening_rev = ranked_candidates(
        rev_fps,
        DeckBackground.fit(rev_fps),
        model,
        model,
        images=provider,
        pool_m=3,
        k_min=2,
        k_max=4,
        p_keep=0.02,
    )
    assert set(ev.b for ev in screening_rev.candidates[anchor.card_id]) == set(cand_ids)
