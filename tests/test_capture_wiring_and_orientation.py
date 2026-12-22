"""Tests for ScannedCard.capture_meta wiring, EXIF Orientation consistency, and grayscale pixel_features."""

from __future__ import annotations

import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Sequence

import numpy as np
import pytest
from PIL import ExifTags, Image, ImageDraw

from recipeboxer.ai.client import ImagePart, LLMClient, LLMRequest, LLMResponse, UsageTokens
from recipeboxer.correlation.engine import GroupingEngine
from recipeboxer.correlation.semantic import SetVerifier, _fetch_image_bytes
from recipeboxer.ingestion.runner import IngestionRunner
from recipeboxer.ingestion.scanner import scan_directory, validate_and_load_card
from recipeboxer.models.domain import CardRole, VisualFingerprint
from recipeboxer.models.features import CaptureMeta
from recipeboxer.models.pipeline import ScanOrderMode
from recipeboxer.storage.cache import FingerprintCache
from recipeboxer.vision.fingerprint import FingerprintV2Response, GeminiVisualExtractor
from recipeboxer.vision.physical_pairing import (
    clear_physical_pairing_cache,
    mirrored_wear_score,
    outline_match_score,
    show_through_score,
)
from recipeboxer.vision.pixel_features import compute_pixel_features
from recipeboxer.vision.preprocessing import (
    crop_card_borders,
    normalize_exif_orientation_bytes,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_asymmetric_card(width: int = 360, height: int = 240, *, stain_top_left: bool = True) -> Image.Image:
    """Creates a landscape recipe card on a dark matte border with distinctive top-left features."""
    bg = Image.new("RGB", (width, height), (35, 35, 35))
    draw = ImageDraw.Draw(bg)
    # Cream card inset with clean border margin
    margin_x, margin_y = 28, 22
    draw.rectangle(
        [margin_x, margin_y, width - margin_x, height - margin_y],
        fill=(242, 236, 220),
    )
    # Horizontal blue ruling lines
    for y in range(margin_y + 34, height - margin_y - 10, 22):
        draw.line([(margin_x + 8, y), (width - margin_x - 8, y)], fill=(140, 175, 210), width=1)
    # Asymmetric dark text bars on upper-left to make orientation unmistakable
    draw.rectangle([margin_x + 16, margin_y + 12, margin_x + 150, margin_y + 24], fill=(25, 25, 30))
    draw.rectangle([margin_x + 16, margin_y + 42, margin_x + 210, margin_y + 50], fill=(30, 30, 35))
    # Distinct coffee/oil stain patch in upper-left or upper-right (for mirrored wear test)
    if stain_top_left:
        draw.ellipse([margin_x + 14, margin_y + 14, margin_x + 68, margin_y + 68], fill=(185, 145, 90))
    else:
        draw.ellipse([width - margin_x - 68, margin_y + 14, width - margin_x - 14, margin_y + 68], fill=(185, 145, 90))
    return bg


def _save_jpeg_with_exif(
    img: Image.Image,
    dest: Path,
    *,
    orientation: Optional[int] = None,
    dto: Optional[str] = None,
    subsec: Optional[str] = None,
    offset: Optional[str] = None,
    make: Optional[str] = None,
    model: Optional[str] = None,
) -> bytes:
    """Saves an image as JPEG with specified EXIF tags and returns the written raw bytes."""
    exif = Image.Exif()
    if orientation is not None:
        exif[274] = orientation
    if make is not None:
        exif[271] = make
    if model is not None:
        exif[272] = model
    if any(v is not None for v in (dto, subsec, offset)):
        exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
        if dto is not None:
            exif_ifd[36867] = dto
        if subsec is not None:
            exif_ifd[37521] = subsec
        if offset is not None:
            exif_ifd[36881] = offset

    has_exif = any(v is not None for v in (orientation, dto, subsec, offset, make, model))
    kwargs: dict[str, Any] = {"format": "JPEG", "quality": 95}
    if has_exif:
        kwargs["exif"] = exif.tobytes()
    img.save(dest, **kwargs)
    return dest.read_bytes()


def _make_exif_rotated_image(upright: Image.Image, orientation: int) -> Image.Image:
    """Applies the inverse transform so that PIL ImageOps.exif_transpose(raw) restores `upright`."""
    if orientation == 1:
        return upright.copy()
    if orientation == 3:
        return upright.transpose(Image.Transpose.ROTATE_180)
    if orientation == 6:
        # Orientation 6 means viewer rotates 90 deg CW (270 CCW) -> store rotated 90 deg CCW
        return upright.transpose(Image.Transpose.ROTATE_90)
    if orientation == 8:
        # Orientation 8 means viewer rotates 270 deg CW (90 CCW) -> store rotated 270 deg CCW
        return upright.transpose(Image.Transpose.ROTATE_270)
    raise ValueError(f"Unsupported test orientation: {orientation}")


class _RecordingFingerprintLLM(LLMClient):
    """Deterministic stub LLMClient recording sent ImagePart payloads."""

    def __init__(self, *, use_batch_api: bool = False) -> None:
        self.calls: List[LLMRequest] = []
        self.use_batch_api = use_batch_api

    async def generate(self, request: LLMRequest) -> LLMResponse[Any]:
        self.calls.append(request)
        parsed = FingerprintV2Response(
            visible_title="Test Lemon Cake",
            first_lines=["Test Lemon Cake", "1 cup sugar"],
            last_lines=["Bake at 350F for 30 min"],
            role=CardRole.SEQUENCE_START,
            role_confidence=0.9,
            has_ingredients=True,
            has_directions=False,
        )
        return LLMResponse(
            parsed=parsed,
            raw_text=parsed.model_dump_json(),
            usage=UsageTokens(input_tokens=10, output_tokens=10, total_tokens=20),
            model=request.model,
        )

    async def generate_batch(
        self,
        requests: Sequence[LLMRequest],
        *,
        max_concurrency: Optional[int] = None,
        allow_partial_errors: bool = False,
    ) -> List[Any]:
        return [await self.generate(r) for r in requests]


# ---------------------------------------------------------------------------
# 1. ScannedCard.capture_meta -> VisualFingerprint.capture wiring tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_capture_meta_wires_on_fresh_and_cached_fingerprint(tmp_path: Path) -> None:
    """capture_meta flows onto fp.capture on both cache miss and FingerprintCache hit."""
    img = _make_asymmetric_card()
    p1 = tmp_path / "scan_01.jpg"
    raw_bytes = _save_jpeg_with_exif(
        img,
        p1,
        orientation=1,
        dto="2026:12:20 14:30:10",
        subsec="420",
        offset="-05:00",
        make="Google",
        model="Pixel 11 Pro Fold",
    )
    expected_sha = hashlib.sha256(raw_bytes).hexdigest().lower()

    card_run1 = validate_and_load_card(p1, natural_sort_index=0)
    assert card_run1.capture_meta is not None
    assert card_run1.capture_meta.source == "exif"
    assert card_run1.capture_meta.natural_sort_index == 0
    assert card_run1.capture_meta.device == "Google Pixel 11 Pro Fold"

    cache = FingerprintCache(":memory:")
    stub_llm = _RecordingFingerprintLLM()
    extractor = GeminiVisualExtractor(llm_client=stub_llm, cache=cache)

    # First call: cache miss -> LLM invoked, capture_meta attached
    fp1 = await extractor.extract(card_run1)
    assert len(stub_llm.calls) == 1
    assert fp1.sha256_hash == expected_sha
    assert fp1.capture is not None
    assert fp1.capture.source == "exif"
    assert fp1.capture.natural_sort_index == 0
    assert fp1.capture.subsec == 420
    assert fp1.capture.device == "Google Pixel 11 Pro Fold"

    # Second call with same file re-scanned at natural_sort_index=7: cache hit -> NO LLM call, new sort index attached
    card_run2 = validate_and_load_card(p1, natural_sort_index=7)
    fp2 = await extractor.extract(card_run2)
    assert len(stub_llm.calls) == 1  # confirmed cache hit
    assert fp2.sha256_hash == expected_sha
    assert fp2.capture is not None
    assert fp2.capture.source == "exif"
    assert fp2.capture.natural_sort_index == 7

    # Also verify extract_batch (batch API enabled) attaches capture_meta on both miss and hit
    batch_cache = FingerprintCache(":memory:")
    batch_llm = _RecordingFingerprintLLM(use_batch_api=True)
    batch_extractor = GeminiVisualExtractor(llm_client=batch_llm, cache=batch_cache)
    fps_b1 = await batch_extractor.extract_batch([card_run1])
    assert len(batch_llm.calls) == 1
    assert fps_b1[0].capture is not None
    assert fps_b1[0].capture.natural_sort_index == 0

    fps_b2 = await batch_extractor.extract_batch([card_run2])
    assert len(batch_llm.calls) == 1  # confirmed batch cache hit
    assert fps_b2[0].capture is not None
    assert fps_b2[0].capture.natural_sort_index == 7


@pytest.mark.asyncio
async def test_ingestion_runner_preserves_capture_meta_on_cache_miss_and_hit(tmp_path: Path) -> None:
    """IngestionRunner attaches ScannedCard.capture_meta on cache miss and cache hit."""
    p = tmp_path / "card_01.jpg"
    _save_jpeg_with_exif(_make_asymmetric_card(), p, dto="2026:12:20 15:00:00", offset="+00:00")

    card_a = validate_and_load_card(p, natural_sort_index=2)
    card_b = validate_and_load_card(p, natural_sort_index=9)

    cache = FingerprintCache(":memory:")
    call_count = 0

    async def _bare_extractor(card: Any) -> VisualFingerprint:
        nonlocal call_count
        call_count += 1
        # Simulate an extractor that does not attach capture itself
        return VisualFingerprint(
            card_id=card.card_id,
            image_path=str(card.file_path),
            sha256_hash=card.sha256_hash,
            role=CardRole.STANDALONE,
            capture=None,
        )

    runner = IngestionRunner(cache=cache, extractor_fn=_bare_extractor)
    res1 = await runner.run([card_a])
    assert call_count == 1
    assert res1.fingerprints[0].capture is not None
    assert res1.fingerprints[0].capture.source == "exif"
    assert res1.fingerprints[0].capture.natural_sort_index == 2

    # Second run with same image at new natural_sort_index -> cache hit with fresh capture_meta
    res2 = await runner.run([card_b])
    assert call_count == 1
    assert res2.cache_hits == 1
    assert res2.fingerprints[0].capture is not None
    assert res2.fingerprints[0].capture.source == "exif"
    assert res2.fingerprints[0].capture.natural_sort_index == 9


@pytest.mark.asyncio
async def test_wired_capture_meta_activates_sequential_exif_tie_breaker(tmp_path: Path) -> None:
    """Scanned EXIF cards flow through fingerprint extraction into GroupingEngine's <=30s sequential bonus."""
    p1 = tmp_path / "IMG_001.jpg"
    p2 = tmp_path / "IMG_002.jpg"
    _save_jpeg_with_exif(_make_asymmetric_card(stain_top_left=True), p1, dto="2026:12:20 12:00:00", offset="+00:00")
    _save_jpeg_with_exif(_make_asymmetric_card(stain_top_left=False), p2, dto="2026:12:20 12:00:12", offset="+00:00")

    scan_res = scan_directory(tmp_path)
    assert len(scan_res.cards) == 2

    stub_llm = _RecordingFingerprintLLM()
    extractor = GeminiVisualExtractor(llm_client=stub_llm)
    fps = [await extractor.extract(c) for c in scan_res.cards]
    # Make card 2 look like a continuation so starts_new_recipe guard does not block the pair
    fps[1].visible_title = None
    fps[1].looks_like_back = True
    fps[1].role = CardRole.SEQUENCE_CONTINUATION
    fps[1].has_ingredients = False
    fps[1].has_directions = True
    fps[1].first_lines = ["Mix well and pour into pan."]

    assert fps[0].capture is not None and fps[0].capture.source == "exif"
    assert fps[1].capture is not None and fps[1].capture.source == "exif"

    class _MapImages:
        def get(self, cid: str) -> Optional[bytes]:
            p = tmp_path / cid
            return p.read_bytes() if p.exists() else None

    engine = GroupingEngine()
    res_unord = await engine.group(fps, _MapImages(), scan_order_mode=ScanOrderMode.UNORDERED)
    res_seq = await engine.group(fps, _MapImages(), scan_order_mode=ScanOrderMode.SEQUENTIAL)

    p_unord = next(ev.p_link for ev in res_unord.evidence if (ev.a, ev.b) == (fps[0].card_id, fps[1].card_id))
    p_seq = next(ev.p_link for ev in res_seq.evidence if (ev.a, ev.b) == (fps[0].card_id, fps[1].card_id))
    assert p_unord is not None and p_seq is not None
    # Sequential mode with <=30s EXIF gap adds +0.05 (capped at 0.98)
    expected_seq = round(min(0.98, p_unord + 0.05), 4)
    assert p_seq == pytest.approx(expected_seq, abs=1e-4)


# ---------------------------------------------------------------------------
# 2. EXIF Orientation consistency tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("orientation", [3, 6])
def test_scanner_and_vision_modules_normalize_exif_orientation(tmp_path: Path, orientation: int) -> None:
    """EXIF-rotated (Orientation=6 / 3) images yield upright dimensions, pixel_features, and physical_pairing."""
    clear_physical_pairing_cache()
    upright_front = _make_asymmetric_card(width=360, height=240, stain_top_left=True)
    # Mirror horizontally so front & back have mirrored stain (simulating physical card flip)
    upright_back = _make_asymmetric_card(width=360, height=240, stain_top_left=False)

    p_front = tmp_path / "front_upright.jpg"
    p_back_upright = tmp_path / "back_upright.jpg"
    p_back_rot = tmp_path / f"back_ori{orientation}.jpg"

    _save_jpeg_with_exif(upright_front, p_front, orientation=1, dto="2026:12:20 10:00:00")
    _save_jpeg_with_exif(upright_back, p_back_upright, orientation=1, dto="2026:12:20 10:00:05")
    rot_raw_bytes = _save_jpeg_with_exif(
        _make_exif_rotated_image(upright_back, orientation),
        p_back_rot,
        orientation=orientation,
        dto="2026:12:20 10:00:05",
    )

    # 1. scanner.validate_and_load_card reports upright (360, 240) and hashes raw file bytes
    card_rot = validate_and_load_card(p_back_rot, natural_sort_index=1)
    assert (card_rot.width, card_rot.height) == (360, 240)
    assert card_rot.sha256_hash == hashlib.sha256(rot_raw_bytes).hexdigest().lower()
    assert card_rot.capture_meta is not None
    assert card_rot.capture_meta.source == "exif"

    # 2. preprocessing.crop_card_borders returns upright dimensions
    cropped_u, _ = crop_card_borders(p_back_upright)
    cropped_r, _ = crop_card_borders(p_back_rot)
    assert abs(cropped_u.width - cropped_r.width) <= 4
    assert abs(cropped_u.height - cropped_r.height) <= 4

    # 3. compute_pixel_features produces matching aspect_ratio, long_edge, ruling, paper_lab
    px_u = compute_pixel_features(p_back_upright)
    px_r = compute_pixel_features(p_back_rot)
    assert px_r.long_edge_px == px_u.long_edge_px == 360
    assert px_r.aspect_ratio == pytest.approx(px_u.aspect_ratio, abs=0.05)
    assert px_r.ruling_kind == px_u.ruling_kind
    lab_diff = sum((a - b) ** 2 for a, b in zip(px_u.paper_lab, px_r.paper_lab)) ** 0.5
    assert lab_diff < 2.0

    # 4. physical_pairing scores match between upright back and EXIF-rotated back
    wear_u = mirrored_wear_score(p_front, p_back_upright)
    wear_r = mirrored_wear_score(p_front, p_back_rot)
    assert wear_u is not None and wear_r is not None
    assert wear_r == pytest.approx(wear_u, abs=0.05)
    assert wear_r > 0.4

    out_u = outline_match_score(p_front, p_back_upright)
    out_r = outline_match_score(p_front, p_back_rot)
    assert out_u is not None and out_r is not None
    assert out_r == pytest.approx(out_u, abs=0.05)

    # show_through_score should execute cleanly without error on EXIF-rotated pair
    _ = show_through_score(p_front, p_back_rot)


@pytest.mark.asyncio
async def test_fingerprint_and_semantic_normalize_only_rotated_exif_bytes(tmp_path: Path) -> None:
    """Orientation=1 passes exact raw bytes untouched; Orientation=6 transposes upright for Gemini."""
    upright = _make_asymmetric_card(width=360, height=240, stain_top_left=True)
    p_ori1 = tmp_path / "ori1.jpg"
    p_ori6 = tmp_path / "ori6.jpg"

    raw_ori1 = _save_jpeg_with_exif(upright, p_ori1, orientation=1, dto="2026:12:20 11:00:00")
    raw_ori6 = _save_jpeg_with_exif(
        _make_exif_rotated_image(upright, 6),
        p_ori6,
        orientation=6,
        dto="2026:12:20 11:00:05",
    )

    # Direct helper checks
    assert normalize_exif_orientation_bytes(raw_ori1) is raw_ori1
    norm_ori6 = normalize_exif_orientation_bytes(raw_ori6)
    assert norm_ori6 != raw_ori6
    with Image.open(io.BytesIO(norm_ori6)) as im6:
        assert im6.size == (360, 240)
        assert im6.getexif().get(274) in (None, 1)

    # Non-image synthetic bytes pass through untouched
    fake = b"not-a-real-image"
    assert normalize_exif_orientation_bytes(fake) is fake

    # GeminiVisualExtractor: Orientation=1 sends exact raw bytes; Orientation=6 sends upright bytes
    # while fp.sha256_hash stays on raw original file bytes!
    stub_llm = _RecordingFingerprintLLM()
    extractor = GeminiVisualExtractor(llm_client=stub_llm)

    card1 = validate_and_load_card(p_ori1, natural_sort_index=0)
    card6 = validate_and_load_card(p_ori6, natural_sort_index=1)

    fp1 = await extractor.extract(card1)
    fp6 = await extractor.extract(card6)

    assert fp1.sha256_hash == hashlib.sha256(raw_ori1).hexdigest().lower()
    assert fp6.sha256_hash == hashlib.sha256(raw_ori6).hexdigest().lower()

    img_parts_1 = [p for p in stub_llm.calls[0].parts if isinstance(p, ImagePart)]
    img_parts_6 = [p for p in stub_llm.calls[1].parts if isinstance(p, ImagePart)]
    assert img_parts_1[0].data == raw_ori1
    assert img_parts_6[0].data != raw_ori6
    with Image.open(io.BytesIO(img_parts_6[0].data)) as sent_im6:
        assert sent_im6.size == (360, 240)
        assert sent_im6.getexif().get(274) in (None, 1)

    # semantic._fetch_image_bytes: Orientation=1 untouched; Orientation=6 upright
    class _RawProvider:
        def get(self, cid: str) -> Optional[bytes]:
            return raw_ori1 if cid == fp1.card_id else raw_ori6

    sem_bytes_1 = _fetch_image_bytes(_RawProvider(), fp1)
    sem_bytes_6 = _fetch_image_bytes(_RawProvider(), fp6)
    assert sem_bytes_1 == raw_ori1
    assert sem_bytes_6 != raw_ori6
    with Image.open(io.BytesIO(sem_bytes_6)) as sent_sem6:
        assert sent_sem6.size == (360, 240)
        assert sent_sem6.getexif().get(274) in (None, 1)


# ---------------------------------------------------------------------------
# 3. Grayscale mode="L" tilted image regression test
# ---------------------------------------------------------------------------

def test_compute_pixel_features_grayscale_tilted_no_crash() -> None:
    """Tilted grayscale (mode='L') image does not crash compute_pixel_features on rotate fillcolor."""
    base = Image.new("L", (400, 260), color=240)
    draw = ImageDraw.Draw(base)
    for y in range(40, 230, 24):
        draw.line([(20, y), (380, y)], fill=80, width=2)
    draw.rectangle([40, 48, 280, 58], fill=20)
    draw.rectangle([40, 96, 310, 106], fill=20)

    # Rotate 5 degrees so abs(deskew_angle) >= 0.2 triggers cropped_card.rotate(...)
    tilted_l = base.rotate(5.0, resample=Image.BILINEAR, expand=False, fillcolor=240)
    assert tilted_l.mode == "L"

    feats = compute_pixel_features(tilted_l)
    assert abs(feats.deskew_angle_deg) >= 0.2
    assert feats.long_edge_px == 400
    assert feats.ink_density is not None and feats.ink_density > 0.0


@pytest.mark.asyncio
async def test_orchestrator_wires_capture_meta_through_stage2_to_stage3(tmp_path: Path) -> None:
    """RecipeBoxerAgent.run_pipeline attaches ScannedCard.capture_meta onto session.fingerprints."""
    from recipeboxer.agent.orchestrator import RecipeBoxerAgent
    from recipeboxer.agent.session import PipelineSession

    p1 = tmp_path / "card_1.jpg"
    p2 = tmp_path / "card_2.jpg"
    _save_jpeg_with_exif(_make_asymmetric_card(stain_top_left=True), p1, dto="2026:12:20 16:00:00", offset="+00:00")
    _save_jpeg_with_exif(_make_asymmetric_card(stain_top_left=False), p2, dto="2026:12:20 16:00:10", offset="+00:00")

    class _BareStage2Extractor:
        """Simulates a custom extractor that returns VisualFingerprint with capture=None."""

        async def extract(self, card: Any) -> VisualFingerprint:
            return VisualFingerprint(
                card_id=card.card_id,
                image_path=str(card.file_path),
                sha256_hash=card.sha256_hash,
                role=CardRole.SEQUENCE_START if card.card_id == "card_1.jpg" else CardRole.SEQUENCE_CONTINUATION,
                visible_title="Apple Pie" if card.card_id == "card_1.jpg" else None,
                has_ingredients=card.card_id == "card_1.jpg",
                has_directions=card.card_id == "card_2.jpg",
                looks_like_back=card.card_id == "card_2.jpg",
                first_lines=["Apple Pie"] if card.card_id == "card_1.jpg" else ["Bake until golden."],
                capture=None,
            )

    cache = FingerprintCache(":memory:")
    agent = RecipeBoxerAgent(cache=cache, visual_extractor=_BareStage2Extractor())
    session = PipelineSession(
        session_id="test_cap_wire",
        config={"scans_dir": str(tmp_path), "scan_order_mode": "sequential", "auto_approve": False},
        cache=cache,
        extractor=_BareStage2Extractor(),
    )

    # Cancel right after HITL pause starts so pipeline stops cleanly after Stage 3 correlation
    import asyncio

    async def _cancel_at_hitl() -> None:
        for _ in range(100):
            if session.proposals or session.state.value == "HITL_PENDING":
                session.cancel()
                return
            await asyncio.sleep(0.02)

    cancel_task = asyncio.create_task(_cancel_at_hitl())
    await agent.run_pipeline(session)
    await cancel_task

    assert "card_1.jpg" in session.fingerprints
    assert "card_2.jpg" in session.fingerprints
    assert session.fingerprints["card_1.jpg"].capture is not None
    assert session.fingerprints["card_1.jpg"].capture.source == "exif"
    assert session.fingerprints["card_1.jpg"].capture.natural_sort_index == 0
    assert session.fingerprints["card_2.jpg"].capture is not None
    assert session.fingerprints["card_2.jpg"].capture.source == "exif"
    assert session.fingerprints["card_2.jpg"].capture.natural_sort_index == 1

