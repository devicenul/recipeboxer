"""Focused tests for Phase 1 Wave 4: Multi-Recipe CardRegion Model,
Normalized BBox Cropping, Fingerprint Multi-Recipe Flagging, and Orchestrator Support.
"""

from __future__ import annotations

import asyncio
import io
import math
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pytest
from PIL import Image

from recipeboxer.agent.orchestrator import RecipeBoxerAgent
from recipeboxer.agent.session import PipelineSession
from recipeboxer.ai.client import ImagePart, LLMStage
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.config import Settings
from recipeboxer.extraction.image_prep import crop_normalized_bbox, prepare_faces
from recipeboxer.extraction.pipeline import ExtractionPipeline
from recipeboxer.extraction.transcribe import FaceTranscript, FaceTranscriptList
from recipeboxer.ingestion.scanner import ScannedCard
from recipeboxer.models.correlation import CorrelationProposal
from recipeboxer.models.domain import (
    CardRegion,
    CardRole,
    PaperColorInfo,
    VisualFingerprint,
)
from recipeboxer.models.hitl import CardSequenceApproval, HITLDecision
from recipeboxer.models.pipeline import PipelineState
from recipeboxer.models.recipe import (
    IngredientLine,
    Recipe,
    RecipeSection,
    RecipeStructureResponse,
    Step,
)
from recipeboxer.prompts import get_prompt
from recipeboxer.storage.cache import FingerprintCache
from recipeboxer.vision.fingerprint import FingerprintV2Response, GeminiVisualExtractor


def _make_split_page_image(width: int = 400, height: int = 600) -> Image.Image:
    """Creates a synthetic two-recipe page: top half bright red, bottom half bright blue."""
    im = Image.new("RGB", (width, height), (240, 40, 40))
    bottom = Image.new("RGB", (width, height // 2), (40, 60, 240))
    im.paste(bottom, (0, height // 2))
    return im


def _sample_recipe_response(title: str = "Top Half Cookies") -> RecipeStructureResponse:
    return RecipeStructureResponse(
        title=title,
        sections=[],
    )


def _sample_recipe(title: str = "Sample Recipe") -> Recipe:
    return Recipe(
        title=title,
        sections=[
            RecipeSection(
                name=None,
                ingredients=[
                    IngredientLine(original_text="1 cup flour", quantity="1", unit="cup", item="flour", source_face=0)
                ],
                steps=[
                    Step(original_text="1. Bake 20 mins.", text="Bake 20 mins.", source_face=0)
                ],
            )
        ],
    )


# ---------------------------------------------------------------------------
# 1. CardRegion Model, Fingerprint Extensions & Prompt
# ---------------------------------------------------------------------------


def test_card_region_and_model_defaults() -> None:
    region = CardRegion(
        region_id="reg_1",
        parent_card_id="page_01",
        bbox=(0.0, 0.0, 0.5, 1.0),
        label="Oatmeal Cookies",
        role="STANDALONE",
    )
    assert region.region_id == "reg_1"
    assert region.parent_card_id == "page_01"
    assert region.bbox == (0.0, 0.0, 0.5, 1.0)
    assert region.label == "Oatmeal Cookies"
    assert region.role == "STANDALONE"

    reg_minimal = CardRegion(region_id="reg_min", parent_card_id="page_01")
    assert reg_minimal.bbox is None
    assert reg_minimal.label is None
    assert reg_minimal.role is None

    # VisualFingerprint backward-compatible defaults
    fp = VisualFingerprint(
        card_id="c1",
        image_path="/tmp/c1.jpg",
        sha256_hash="0" * 64,
        role=CardRole.STANDALONE,
    )
    assert fp.contains_multiple_recipes is False
    assert fp.recipe_count_estimate == 1
    assert fp.visible_titles == []
    assert fp.proposed_regions == []

    # CardSequenceApproval & Recipe backward-compatible defaults + region attachment
    approval = CardSequenceApproval(
        proposal_id="prop_1",
        ordered_card_ids=["page_01"],
        regions=[region],
    )
    assert approval.regions == [region]
    assert CardSequenceApproval(proposal_id="p_plain", ordered_card_ids=["c1"]).regions == []

    recipe = Recipe(title="Oatmeal Cookies", card_regions=[region])
    assert recipe.card_regions == [region]
    assert Recipe(title="Plain").card_regions == []


def test_fingerprint_v2_prompt_distinguishes_multi_recipe_vs_multi_section() -> None:
    prompt_text = get_prompt("fingerprint_v2").text
    assert "contains_multiple_recipes" in prompt_text
    assert "recipe_count_estimate" in prompt_text
    assert "visible_titles" in prompt_text
    lower = prompt_text.lower()
    assert "frosting" in lower or "glaze" in lower
    assert "1 recipe" in lower or "single recipe" in lower


def test_fingerprint_v2_response_gemini_schema_compatible() -> None:
    from google.genai import _transformers

    schema = _transformers.t_schema(None, FingerprintV2Response)
    assert "contains_multiple_recipes" in schema.properties
    assert "recipe_count_estimate" in schema.properties
    assert "visible_titles" in schema.properties
    assert "proposed_regions" in schema.properties


@pytest.mark.asyncio
async def test_fingerprint_maps_multi_recipe_fields_and_offline_defaults(tmp_path: Path) -> None:
    img_path = tmp_path / "two_up.jpg"
    _make_split_page_image(200, 300).save(img_path)

    resp = FingerprintV2Response(
        visible_title="Ginger Snaps",
        first_lines=["Ginger Snaps"],
        last_lines=["Bake 12m."],
        role=CardRole.STANDALONE,
        contains_multiple_recipes=True,
        recipe_count_estimate=2,
        visible_titles=["Ginger Snaps", "Molasses Drops"],
        proposed_regions=[
            {
                "region_id": "reg_top",
                "parent_card_id": "two_up.jpg",
                "bbox": [0.0, 0.0, 0.48, 1.0],
                "label": "Ginger Snaps",
                "role": "STANDALONE",
            },
            {
                "region_id": "reg_bot",
                "bbox": (0.52, 0.0, 1.0, 1.0),
                "label": "Molasses Drops",
            },
        ],
    )
    client = ScriptedLLMClient([resp])
    fp = await GeminiVisualExtractor(llm_client=client).extract(img_path)

    assert fp.contains_multiple_recipes is True
    assert fp.recipe_count_estimate == 2
    assert fp.visible_titles == ["Ginger Snaps", "Molasses Drops"]
    assert len(fp.proposed_regions) == 2
    assert isinstance(fp.proposed_regions[0], CardRegion)
    assert fp.proposed_regions[0].bbox == (0.0, 0.0, 0.48, 1.0)
    assert fp.proposed_regions[1].parent_card_id == "two_up.jpg"
    assert fp.proposed_regions[1].bbox == (0.52, 0.0, 1.0, 1.0)

    # Offline degraded fallback keeps single-recipe defaults
    offline_fp = await GeminiVisualExtractor(api_key=None).extract(img_path)
    assert offline_fp.degraded is True
    assert offline_fp.contains_multiple_recipes is False
    assert offline_fp.recipe_count_estimate == 1
    assert offline_fp.visible_titles == []
    assert offline_fp.proposed_regions == []


# ---------------------------------------------------------------------------
# 2. Normalized BBox Cropping (image_prep & pipeline)
# ---------------------------------------------------------------------------


def test_crop_normalized_bbox_crops_clamps_and_guards_invalid() -> None:
    page = _make_split_page_image(width=400, height=600)

    # Exact top half without padding
    top_exact = crop_normalized_bbox(page, (0.0, 0.0, 0.5, 1.0), padding_frac=0.0)
    assert top_exact.size == (400, 300)
    top_arr = np.array(top_exact)
    assert top_arr[:, :, 0].mean() > 200  # red
    assert top_arr[:, :, 2].mean() < 80

    # Bottom half with default padding (0.025): ymin 0.5 - 0.025 = 0.475 -> y=285..600 -> height 315
    bot_padded = crop_normalized_bbox(page, (0.5, 0.0, 1.0, 1.0))
    assert bot_padded.size == (400, 315)
    assert np.array(bot_padded)[-10:, :, 2].mean() > 200  # blue

    # Out-of-bounds coordinates clamp cleanly to image dimensions
    clamped = crop_normalized_bbox(page, (-0.5, -0.2, 1.4, 1.5), padding_frac=0.025)
    assert clamped.size == (400, 600)

    # Invalid / degenerate bboxes return original image unchanged
    for bad_bbox in (
        (0.6, 0.0, 0.4, 1.0),  # inverted y
        (0.0, 0.8, 1.0, 0.2),  # inverted x
        (0.5, 0.0, 0.5, 1.0),  # zero height
        (1.2, 0.0, 1.5, 1.0),  # completely outside [0, 1]
        (math.nan, 0.0, 0.5, 1.0),
    ):
        res = crop_normalized_bbox(page, bad_bbox)  # type: ignore[arg-type]
        assert res.size == page.size


def test_prepare_faces_crops_each_face_to_region_bbox(tmp_path: Path) -> None:
    page_path = tmp_path / "split_page.png"
    _make_split_page_image(width=400, height=600).save(page_path)

    top_faces = prepare_faces(
        [page_path],
        enhance=False,
        region_bboxes=[(0.0, 0.0, 0.45, 1.0)],
    )
    bot_faces = prepare_faces(
        [page_path],
        enhance=False,
        region_bboxes=[(0.55, 0.0, 1.0, 1.0)],
    )
    assert len(top_faces) == 1
    assert len(bot_faces) == 1

    with Image.open(io.BytesIO(top_faces[0].data)) as top_im:
        top_rgb = np.array(top_im.convert("RGB"))
        assert top_rgb[:, :, 0].mean() > 180
        assert top_rgb[:, :, 2].mean() < 90

    with Image.open(io.BytesIO(bot_faces[0].data)) as bot_im:
        bot_rgb = np.array(bot_im.convert("RGB"))
        assert bot_rgb[:, :, 2].mean() > 180
        assert bot_rgb[:, :, 0].mean() < 90


@pytest.mark.asyncio
async def test_pipeline_skips_upfront_transcript_reuse_when_region_cropped(tmp_path: Path) -> None:
    page_path = tmp_path / "multi_page.jpg"
    _make_split_page_image(width=400, height=600).save(page_path)

    # Full-page fingerprint has clean high-confidence transcript containing sibling recipe text
    full_page_fp = VisualFingerprint(
        card_id=page_path.name,
        image_path=str(page_path),
        sha256_hash="a" * 64,
        role=CardRole.STANDALONE,
        full_transcript="Recipe One\n1 cup sugar\n\nRecipe Two\n2 cups oats",
        ocr_confidence=0.96,
        contains_multiple_recipes=True,
        recipe_count_estimate=2,
        visible_titles=["Recipe One", "Recipe Two"],
    )

    client = ScriptedLLMClient([
        FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Recipe One\n1 cup sugar", confidence=0.95)]),
        _sample_recipe_response("Recipe One"),
    ])
    pipeline = ExtractionPipeline(
        llm_client=client,
        settings=Settings(quality_profile="balanced"),
        grounding=AsyncMock(side_effect=lambda r, t, c, s, **kw: (r, [])),
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )

    result = await pipeline.run(
        [page_path],
        precomputed_fingerprints={full_page_fp.card_id: full_page_fp},
        region_bboxes=[(0.0, 0.0, 0.45, 1.0)],
    )

    # Must NOT reuse full-page transcript; must run TRANSCRIBE on the cropped face
    assert "transcribe" in result.passes
    assert "transcribe_reused" not in result.passes
    assert len(client.requests) == 2
    assert client.requests[0].stage == LLMStage.TRANSCRIBE
    assert client.requests[1].stage == LLMStage.STRUCTURE

    # Verify the image sent to TRANSCRIBE is cropped to the top (red) region only
    trans_img_part = next(p for p in client.requests[0].parts if isinstance(p, ImagePart))
    with Image.open(io.BytesIO(trans_img_part.data)) as cropped_im:
        arr = np.array(cropped_im.convert("RGB"))
        assert arr.shape[0] < 320
        assert arr[:, :, 0].mean() > 180
        assert arr[:, :, 2].mean() < 90


# ---------------------------------------------------------------------------
# 3. Orchestrator Multi-Recipe Region Support
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_orchestrator_allows_distinct_regions_on_same_parent_card_and_crops(
    tmp_path: Path,
) -> None:
    page_path = tmp_path / "sheet_01.jpg"
    _make_split_page_image(width=400, height=600).save(page_path)

    fp_page = VisualFingerprint(
        card_id="sheet_01",
        image_path=str(page_path),
        sha256_hash="b" * 64,
        role=CardRole.STANDALONE,
        paper_color=PaperColorInfo(lab_l=95.0, lab_a=0.0, lab_b=2.0),
        full_transcript="Top Pie\n1 cup berries\n\nBottom Tart\n2 cups apples",
        ocr_confidence=0.95,
        contains_multiple_recipes=True,
        recipe_count_estimate=2,
        visible_titles=["Top Pie", "Bottom Tart"],
    )

    reg_top = CardRegion(
        region_id="reg_top",
        parent_card_id="sheet_01",
        bbox=(0.0, 0.0, 0.45, 1.0),
        label="Top Pie",
    )
    reg_bot = CardRegion(
        region_id="reg_bot",
        parent_card_id="sheet_01",
        bbox=(0.55, 0.0, 1.0, 1.0),
        label="Bottom Tart",
    )

    # 2 recipes x (TRANSCRIBE + STRUCTURE) = 4 scripted LLM responses
    # (upfront reuse is skipped because each approval targets a cropped sub-region)
    client = ScriptedLLMClient([
        FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Top Pie\n1 cup berries", confidence=0.95)]),
        _sample_recipe_response("Top Pie"),
        FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Bottom Tart\n2 cups apples", confidence=0.95)]),
        _sample_recipe_response("Bottom Tart"),
    ])
    cache = FingerprintCache(":memory:")
    settings = Settings(quality_profile="economy", llm_max_concurrency=1)
    session = PipelineSession(
        session_id="sess_multi_region",
        settings=settings,
        cache=cache,
        config={"scans_dir": str(tmp_path), "auto_approve": False},
        mock_client=client,
    )
    session.cards = [ScannedCard(card_id="sheet_01", file_path=page_path, sha256_hash="b" * 64)]
    session.fingerprints = {"sheet_01": fp_page}
    session.proposals = [
        CorrelationProposal(proposal_id="p_sheet", ordered_card_ids=["sheet_01"], recommended_action="STANDALONE"),
    ]

    async def _submit_split_approvals() -> None:
        for _ in range(100):
            if session.state == PipelineState.HITL_PENDING:
                session.submit_approval(
                    approvals=[
                        CardSequenceApproval(
                            proposal_id="p_sheet_1",
                            ordered_card_ids=["sheet_01"],
                            decision=HITLDecision.APPROVE,
                            regions=[reg_top],
                        ),
                        CardSequenceApproval(
                            proposal_id="p_sheet_2",
                            ordered_card_ids=["sheet_01"],
                            decision=HITLDecision.APPROVE,
                            regions=[reg_bot],
                        ),
                    ]
                )
                return
            await asyncio.sleep(0.01)

    agent = RecipeBoxerAgent(settings=settings, cache=cache)
    await asyncio.gather(agent.run_pipeline(session), _submit_split_approvals())

    assert session.state == PipelineState.COMPLETED
    assert len(session.recipes) == 2

    by_title = {r.title: r for r in session.recipes}
    assert set(by_title.keys()) == {"Top Pie", "Bottom Tart"}
    assert by_title["Top Pie"].card_ids == ["sheet_01"]
    assert by_title["Top Pie"].card_regions == [reg_top]
    assert by_title["Bottom Tart"].card_ids == ["sheet_01"]
    assert by_title["Bottom Tart"].card_regions == [reg_bot]

    # Both extractions ran TRANSCRIBE + STRUCTURE (4 LLM calls total) with distinct cropped images
    trans_reqs = [req for req in client.requests if req.stage == LLMStage.TRANSCRIBE]
    assert len(trans_reqs) == 2
    img0 = next(p for p in trans_reqs[0].parts if isinstance(p, ImagePart))
    img1 = next(p for p in trans_reqs[1].parts if isinstance(p, ImagePart))
    with Image.open(io.BytesIO(img0.data)) as im0, Image.open(io.BytesIO(img1.data)) as im1:
        assert np.array(im0.convert("RGB"))[:, :, 0].mean() > 180
        assert np.array(im1.convert("RGB"))[:, :, 2].mean() > 180


@pytest.mark.asyncio
async def test_orchestrator_deduplicates_identical_region_and_whole_card_duplicates(
    tmp_path: Path,
) -> None:
    page_path = tmp_path / "dup_sheet.jpg"
    _make_split_page_image(width=200, height=300).save(page_path)

    fp = VisualFingerprint(
        card_id="dup_sheet",
        image_path=str(page_path),
        sha256_hash="c" * 64,
        role=CardRole.STANDALONE,
    )
    reg_same = CardRegion(
        region_id="reg_1",
        parent_card_id="dup_sheet",
        bbox=(0.0, 0.0, 0.5, 1.0),
        label="Duplicate Region",
    )

    # Only 1 recipe extraction should occur when two approvals share identical region_id + bbox
    client = ScriptedLLMClient([
        FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Cookie\n1 cup sugar", confidence=0.95)]),
        _sample_recipe_response("Cookie"),
    ])
    cache = FingerprintCache(":memory:")
    settings = Settings(quality_profile="economy", llm_max_concurrency=1)
    session = PipelineSession(
        session_id="sess_dup_region",
        settings=settings,
        cache=cache,
        config={"scans_dir": str(tmp_path), "auto_approve": False},
        mock_client=client,
    )
    session.cards = [ScannedCard(card_id="dup_sheet", file_path=page_path, sha256_hash="c" * 64)]
    session.fingerprints = {"dup_sheet": fp}
    session.proposals = [
        CorrelationProposal(proposal_id="p_1", ordered_card_ids=["dup_sheet"], recommended_action="STANDALONE"),
    ]

    async def _submit_duplicate_region() -> None:
        for _ in range(100):
            if session.state == PipelineState.HITL_PENDING:
                session.submit_approval(
                    approvals=[
                        CardSequenceApproval(
                            proposal_id="p_1a",
                            ordered_card_ids=["dup_sheet"],
                            decision=HITLDecision.APPROVE,
                            regions=[reg_same],
                        ),
                        CardSequenceApproval(
                            proposal_id="p_1b",
                            ordered_card_ids=["dup_sheet"],
                            decision=HITLDecision.APPROVE,
                            regions=[reg_same.model_copy()],
                        ),
                    ]
                )
                return
            await asyncio.sleep(0.01)

    agent = RecipeBoxerAgent(settings=settings, cache=cache)
    await asyncio.gather(agent.run_pipeline(session), _submit_duplicate_region())

    assert session.state == PipelineState.COMPLETED
    assert len(session.recipes) == 1
    assert session.recipes[0].card_regions == [reg_same]
