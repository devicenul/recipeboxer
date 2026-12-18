"""Focused tests for Phase 1 Wave 3: Unified Upfront OCR, Text-First SetVerifier, and Stage 5 Reuse."""

from __future__ import annotations

from pathlib import Path
from typing import Dict
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from recipeboxer.agent.orchestrator import RecipeBoxerAgent
from recipeboxer.agent.session import PipelineSession
from recipeboxer.ai.client import ImagePart, LLMStage, TextPart
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.config import Settings
from recipeboxer.correlation.content import _extract_raw_text_lines, content_features
from recipeboxer.correlation.semantic import SetVerificationResponse, SetVerifier
from recipeboxer.extraction.image_prep import PreparedFace
from recipeboxer.extraction.pipeline import ExtractionPipeline
from recipeboxer.extraction.structure import structure
from recipeboxer.extraction.transcribe import FaceTranscript, FaceTranscriptList, Transcript
from recipeboxer.models.domain import (
    BoundaryText,
    CardRole,
    PaperColorInfo,
    PaperRulingInfo,
    PaperRulingType,
    VisualFingerprint,
)
from recipeboxer.models.recipe import (
    IllegibleSpan,
    IngredientLine,
    Recipe,
    RecipeSection,
    Step,
)
from recipeboxer.prompts import get_prompt
from recipeboxer.vision.fingerprint import FingerprintV2Response, GeminiVisualExtractor

DUMMY_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n"
    b"\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d"
    b"\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b"
    b"\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05"
    b"\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03"
    b"\x04\x05\x06\x07\x08\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xbf"
    b"\x00\xff\xd9"
)


class _DictImageProvider:
    def __init__(self, mapping: Dict[str, bytes]) -> None:
        self._mapping = mapping

    def get(self, card_id: str) -> bytes:
        return self._mapping.get(card_id, b"")


def _make_fp(
    card_id: str,
    sha256: str,
    *,
    image_path: str = "",
    role: CardRole = CardRole.SEQUENCE_START,
    title: str | None = None,
    first_lines: list[str] | None = None,
    last_lines: list[str] | None = None,
    full_transcript: str | None = None,
    illegible_spans: list[str] | None = None,
    margin_notes: list[str] | None = None,
    ocr_confidence: float | None = None,
    has_ingredients: bool | None = None,
    has_directions: bool | None = None,
    looks_like_back: bool | None = None,
    script_descriptor: str | None = None,
) -> VisualFingerprint:
    return VisualFingerprint(
        card_id=card_id,
        image_path=image_path or f"/fake/{card_id}",
        sha256_hash=sha256,
        role=role,
        visible_title=title,
        first_lines=first_lines or [],
        last_lines=last_lines or [],
        has_ingredients=has_ingredients,
        has_directions=has_directions,
        looks_like_back=looks_like_back,
        script_descriptor=script_descriptor,
        paper_color=PaperColorInfo(tone_name="OFF_WHITE_CREAM", hex_approx="#F5EFE0", lab_l=94.0, lab_a=0.5, lab_b=8.0),
        ruling=PaperRulingInfo(has_ruling=True, ruling_type=PaperRulingType.STANDARD_RULED_BLUE),
        full_transcript=full_transcript,
        illegible_spans=illegible_spans or [],
        margin_notes=margin_notes or [],
        ocr_confidence=ocr_confidence,
    )


# ---------------------------------------------------------------------------
# 1. Unified Upfront OCR Fields on Fingerprint
# ---------------------------------------------------------------------------


def test_fingerprint_v2_prompt_mentions_upfront_ocr_fields() -> None:
    prompt_text = get_prompt("fingerprint_v2").text
    for field in ("full_transcript", "[illegible]", "illegible_spans", "margin_notes", "ocr_confidence"):
        assert field in prompt_text


@pytest.mark.asyncio
async def test_fingerprint_extract_maps_upfront_ocr_fields(tmp_path: Path) -> None:
    img_path = tmp_path / "sample_scan.jpg"
    Image.new("RGB", (200, 140), color=(250, 245, 232)).save(img_path)

    resp = FingerprintV2Response(
        visible_title="Molasses Spice Cookies",
        first_lines=["Molasses Spice Cookies", "1/2 cup dark molasses"],
        last_lines=["Roll into balls before chilling."],
        role=CardRole.SEQUENCE_START,
        full_transcript=(
            "Molasses Spice Cookies\n"
            "1/2 cup dark molasses\n"
            "2 cups sifted pastry flour\n"
            "1 tsp ground ginger\n"
            "Roll into balls before chilling."
        ),
        illegible_spans=[],
        margin_notes=["Aunt Bea's Christmas batch"],
        ocr_confidence=0.93,
    )
    client = ScriptedLLMClient([resp])
    extractor = GeminiVisualExtractor(llm_client=client)

    fp = await extractor.extract(img_path)

    assert len(client.requests) == 1
    assert fp.full_transcript is not None and "2 cups sifted pastry flour" in fp.full_transcript
    assert fp.illegible_spans == []
    assert fp.margin_notes == ["Aunt Bea's Christmas batch"]
    assert fp.ocr_confidence == pytest.approx(0.93)


@pytest.mark.asyncio
async def test_offline_degraded_fingerprint_leaves_ocr_fields_empty(tmp_path: Path) -> None:
    img_path = tmp_path / "offline_scan.jpg"
    Image.new("RGB", (200, 140), color=(250, 245, 232)).save(img_path)

    extractor = GeminiVisualExtractor(api_key=None)
    fp = await extractor.extract(img_path)

    assert fp.degraded is True
    assert fp.full_transcript is None
    assert fp.illegible_spans == []
    assert fp.margin_notes == []
    assert fp.ocr_confidence is None


# ---------------------------------------------------------------------------
# 2. Full-Text Deterministic Correlation Features
# ---------------------------------------------------------------------------


def test_extract_raw_text_lines_dedups_and_preserves_tail() -> None:
    fp = _make_fp(
        "c1",
        "a" * 64,
        title="Starberry Tart",
        first_lines=["Starberry Tart", "1 cup starberry puree"],
        last_lines=["(over)"],
        full_transcript="Starberry Tart\n1 cup starberry puree\n2 tbsp cardamom butter\nBake 30 mins.\n(over)",
    )
    lines = _extract_raw_text_lines(fp)

    assert lines == [
        "Starberry Tart",
        "1 cup starberry puree",
        "2 tbsp cardamom butter",
        "Bake 30 mins.",
        "(over)",
    ]


def test_full_transcript_enables_content_xref_and_step_continuity() -> None:
    # Boundary lines alone have NO overlap and NO step numbers; middle lines hold ingredients & steps.
    fp_a_no_full = _make_fp(
        "a",
        "1" * 64,
        title="Maple Buckwheat Tart",
        first_lines=["Maple Buckwheat Tart"],
        last_lines=["Prepare crust first."],
        has_ingredients=True,
        has_directions=True,
    )
    fp_b_no_full = _make_fp(
        "b",
        "2" * 64,
        role=CardRole.SEQUENCE_CONTINUATION,
        first_lines=["Continue baking until set."],
        last_lines=["Serve warm."],
        looks_like_back=True,
        has_directions=True,
    )

    feats_no_full = {f.name: f for f in content_features(fp_a_no_full, fp_b_no_full)}
    assert feats_no_full["content_xref"].raw == 0.0
    assert feats_no_full["step_continuity"].raw is None

    fp_a_full = fp_a_no_full.model_copy(
        update={
            "full_transcript": (
                "Maple Buckwheat Tart\n"
                "1 cup buckwheat groats\n"
                "1/2 cup smoked maple syrup\n"
                "1. Toast buckwheat groats in skillet.\n"
                "2. Whisk smoked maple syrup into batter.\n"
                "Prepare crust first."
            )
        }
    )
    fp_b_full = fp_b_no_full.model_copy(
        update={
            "full_transcript": (
                "Continue baking until set.\n"
                "3. Pour buckwheat groats and smoked maple syrup glaze over crust.\n"
                "Serve warm."
            )
        }
    )

    feats_full = {f.name: f for f in content_features(fp_a_full, fp_b_full)}
    assert feats_full["content_xref"].raw is not None and feats_full["content_xref"].raw > 0.3
    assert feats_full["step_continuity"].raw == 1.0


# ---------------------------------------------------------------------------
# 3. Two-Tier Text-First SetVerifier
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_set_verifier_text_first_high_confidence_skips_images() -> None:
    anchor = _make_fp(
        "anchor_front",
        "11" * 32,
        title="Saffron Brioche",
        first_lines=["Saffron Brioche"],
        last_lines=["Knead 10 minutes (over)"],
        full_transcript="Saffron Brioche\n3 cups bread flour\n1/2 tsp saffron threads\nKnead 10 minutes (over)",
        ocr_confidence=0.92,
        script_descriptor="neat blue cursive",
        has_ingredients=True,
        has_directions=True,
    )
    cand = _make_fp(
        "cand_back",
        "22" * 32,
        role=CardRole.SEQUENCE_CONTINUATION,
        first_lines=["Shape brioche loaves and proof."],
        last_lines=["Bake at 375F."],
        full_transcript="Shape brioche loaves and proof.\nBrush with saffron glaze.\nBake at 375F.",
        ocr_confidence=0.90,
        looks_like_back=True,
        has_directions=True,
    )
    images = _DictImageProvider({"anchor_front": DUMMY_JPEG, "cand_back": DUMMY_JPEG})
    client = ScriptedLLMClient([
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Brush with saffron glaze.", "Knead 10 minutes (over)"],
            confidence=0.94,
        )
    ])

    verifier = SetVerifier(llm_client=client)
    res = await verifier.verify(anchor, [cand], images=images)

    assert len(client.requests) == 1
    req = client.requests[0]
    assert not any(isinstance(p, ImagePart) for p in req.parts)
    joined_text = "\n".join(p.text for p in req.parts if isinstance(p, TextPart))
    assert "3 cups bread flour" in joined_text
    assert "Paper CIELAB:" in joined_text
    assert "Paper ruling:" in joined_text
    assert "Script / typography:" in joined_text
    assert res.continuations == ["cand_back"]
    assert res.confidence == 0.94
    assert len(res.verified_quotes) == 2
    assert res.unverified_quotes == []


@pytest.mark.asyncio
async def test_set_verifier_text_first_flags_hallucinated_quote_with_has_full_text() -> None:
    anchor = _make_fp(
        "anchor_1",
        "11" * 32,
        title="Oatmeal Cookies",
        full_transcript="Oatmeal Cookies\n2 cups rolled oats\n1 cup brown sugar",
        ocr_confidence=0.95,
    )
    cand = _make_fp(
        "cand_1",
        "22" * 32,
        role=CardRole.SEQUENCE_CONTINUATION,
        full_transcript="Bake at 350F for 12 minutes.",
        ocr_confidence=0.95,
    )
    client = ScriptedLLMClient([
        SetVerificationResponse(
            continuations=[],
            rejected=["Candidate 1"],
            evidence_quotes=["Fold in 4 cups anchovy paste"],
            confidence=0.20,  # outside [0.35, 0.75] so no escalation, 0.20*0.5 = 0.10
        )
    ])

    verifier = SetVerifier(llm_client=client)
    res = await verifier.verify(anchor, [cand])

    assert len(client.requests) == 1
    assert res.unverified_quotes == ["Fold in 4 cups anchovy paste"]
    assert res.unchecked_quotes == []
    assert res.confidence == pytest.approx(0.10)
    assert any("UNVERIFIED_QUOTE" in f for f in res.flags)


@pytest.mark.asyncio
async def test_set_verifier_text_first_escalates_on_ambiguous_confidence() -> None:
    anchor = _make_fp(
        "anchor_ambig",
        "aa" * 32,
        title="Herb Biscuits",
        full_transcript="Herb Biscuits\n2 cups flour\n1 tbsp thyme",
        ocr_confidence=0.91,
    )
    cand = _make_fp(
        "cand_ambig",
        "bb" * 32,
        role=CardRole.SEQUENCE_CONTINUATION,
        full_transcript="Roll dough and bake 15 mins.",
        ocr_confidence=0.89,
    )
    images = _DictImageProvider({"anchor_ambig": DUMMY_JPEG, "cand_ambig": DUMMY_JPEG})
    client = ScriptedLLMClient([
        # Tier 1 text-only response in ambiguous band [0.35, 0.75]
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Roll dough and bake 15 mins."],
            confidence=0.55,
        ),
        # Tier 2 multimodal escalated response
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Herb Biscuits", "Roll dough and bake 15 mins."],
            confidence=0.91,
        ),
    ])

    verifier = SetVerifier(llm_client=client)
    res = await verifier.verify(anchor, [cand], images=images)

    assert len(client.requests) == 2
    assert not any(isinstance(p, ImagePart) for p in client.requests[0].parts)
    assert sum(1 for p in client.requests[1].parts if isinstance(p, ImagePart)) == 2
    assert res.confidence == 0.91
    assert res.continuations == ["cand_ambig"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason,cand_kwargs",
    [
        ("missing_transcript", {"full_transcript": None, "ocr_confidence": None}),
        ("illegible_spans", {"full_transcript": "Bake [illegible]", "illegible_spans": ["[illegible]"], "ocr_confidence": 0.90}),
        ("low_confidence", {"full_transcript": "Bake 10 mins", "ocr_confidence": 0.72}),
    ],
)
async def test_set_verifier_falls_back_to_multimodal_when_ineligible(
    reason: str,
    cand_kwargs: dict,
) -> None:
    anchor = _make_fp(
        "anchor_mm",
        "cc" * 32,
        title="Ginger Cake",
        full_transcript="Ginger Cake\n1 cup molasses",
        ocr_confidence=0.95,
    )
    cand = _make_fp("cand_mm", "dd" * 32, role=CardRole.SEQUENCE_CONTINUATION, **cand_kwargs)
    images = _DictImageProvider({"anchor_mm": DUMMY_JPEG, "cand_mm": DUMMY_JPEG})
    client = ScriptedLLMClient([
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Ginger Cake"],
            confidence=0.89,
        )
    ])

    verifier = SetVerifier(llm_client=client)
    res = await verifier.verify(anchor, [cand], images=images)

    assert len(client.requests) == 1, f"Expected direct multimodal call for {reason}"
    assert sum(1 for p in client.requests[0].parts if isinstance(p, ImagePart)) == 2
    assert res.continuations == ["cand_mm"]


# ---------------------------------------------------------------------------
# 4. Stage 5 Transcript Reuse (pipeline.py, structure.py, orchestrator.py)
# ---------------------------------------------------------------------------


def _sample_recipe_response(title: str = "Gingerbread") -> Recipe:
    return Recipe(
        title=title,
        sections=[
            RecipeSection(
                name=None,
                ingredients=[
                    IngredientLine(original_text="2 cups flour", quantity="2", unit="cups", item="flour", source_face=0)
                ],
                steps=[
                    Step(original_text="1. Bake 30 mins.", text="Bake 30 mins.", source_face=0)
                ],
            )
        ],
    )


@pytest.mark.asyncio
async def test_pipeline_reuses_clean_upfront_transcript_and_skips_transcribe_and_images(tmp_path: Path) -> None:
    img1 = tmp_path / "card_front.jpg"
    img2 = tmp_path / "card_back.jpg"
    img1.write_bytes(DUMMY_JPEG)
    img2.write_bytes(DUMMY_JPEG)

    fp1 = _make_fp(
        img1.name,
        "1" * 64,
        image_path=str(img1),
        full_transcript="Gingerbread\n2 cups flour\n1/2 cup molasses",
        margin_notes=["From Grandma's tin"],
        ocr_confidence=0.94,
    )
    fp2 = _make_fp(
        img2.name,
        "2" * 64,
        image_path=str(img2),
        role=CardRole.SEQUENCE_CONTINUATION,
        full_transcript="1. Bake 30 mins.",
        ocr_confidence=0.91,
    )

    # Only ONE response needed (STRUCTURE), because TRANSCRIBE is skipped!
    client = ScriptedLLMClient([_sample_recipe_response()])
    settings = Settings(quality_profile="balanced")
    pipeline = ExtractionPipeline(
        llm_client=client,
        settings=settings,
        grounding=AsyncMock(side_effect=lambda r, t, c, s, **kw: (r, [])),
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )

    result = await pipeline.run(
        [img1, img2],
        precomputed_fingerprints={fp1.card_id: fp1, fp2.card_id: fp2},
    )

    assert result.calls == 2  # 1 structure + 1 mocked grounding pass count; LLM client saw only 1 request
    assert len(client.requests) == 1
    struct_req = client.requests[0]
    assert struct_req.stage == LLMStage.STRUCTURE
    assert not any(isinstance(p, ImagePart) for p in struct_req.parts)
    assert "transcribe" not in result.passes
    assert "transcribe_reused" in result.passes
    assert len(result.transcript.faces) == 2
    assert result.transcript.faces[0].margin_notes == ["From Grandma's tin"]
    assert any(n.text == "From Grandma's tin" for n in result.recipe.notes)


@pytest.mark.asyncio
async def test_pipeline_falls_back_to_transcribe_for_best_profile_or_illegible(tmp_path: Path) -> None:
    img1 = tmp_path / "card_1.jpg"
    img1.write_bytes(DUMMY_JPEG)

    clean_fp = _make_fp(
        img1.name,
        "3" * 64,
        image_path=str(img1),
        full_transcript="Apple Crisp\n4 apples",
        ocr_confidence=0.95,
    )

    # Case A: quality_profile == "best" forces normal transcribe + image attachment in structure
    client_best = ScriptedLLMClient([
        FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Apple Crisp\n4 apples", confidence=0.96)]),
        _sample_recipe_response("Apple Crisp"),
    ])
    pipeline_best = ExtractionPipeline(
        llm_client=client_best,
        settings=Settings(quality_profile="best"),
        grounding=AsyncMock(side_effect=lambda r, t, c, s, **kw: (r, [])),
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )
    res_best = await pipeline_best.run([img1], precomputed_fingerprints={clean_fp.card_id: clean_fp})
    assert "transcribe" in res_best.passes
    assert len(client_best.requests) == 2
    assert client_best.requests[0].stage == LLMStage.TRANSCRIBE
    assert client_best.requests[1].stage == LLMStage.STRUCTURE
    assert any(isinstance(p, ImagePart) for p in client_best.requests[1].parts)

    # Case B: fingerprint has illegible_spans -> forces normal transcribe + image attachment when illegible
    dirty_fp = clean_fp.model_copy(update={"illegible_spans": ["smudged line"]})
    client_dirty = ScriptedLLMClient([
        FaceTranscriptList(
            faces=[
                FaceTranscript(
                    face_index=0,
                    text="Apple Crisp\n4 [illegible: stain] apples",
                    illegible_spans=[IllegibleSpan(reason="stain")],
                    confidence=0.70,
                )
            ]
        ),
        _sample_recipe_response("Apple Crisp"),
    ])
    pipeline_dirty = ExtractionPipeline(
        llm_client=client_dirty,
        settings=Settings(quality_profile="balanced"),
        grounding=AsyncMock(side_effect=lambda r, t, c, s, **kw: (r, [])),
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )
    res_dirty = await pipeline_dirty.run([img1], precomputed_fingerprints={dirty_fp.card_id: dirty_fp})
    assert "transcribe" in res_dirty.passes
    assert len(client_dirty.requests) == 2
    assert any(isinstance(p, ImagePart) for p in client_dirty.requests[1].parts)


@pytest.mark.asyncio
async def test_structure_image_attachment_policy() -> None:
    faces = [
        PreparedFace(
            face_index=0,
            n_faces=1,
            data=DUMMY_JPEG,
            mime_type="image/jpeg",
            variant="standard",
            long_edge_px=1280,
            label="Face 1 of 1",
        )
    ]
    clean_transcript = Transcript(
        faces=[FaceTranscript(face_index=0, text="Lemon Cake\n1 cup sugar\nBake 30 mins.", confidence=0.93)],
        model="gemini-4-hydrogen",
        prompt_id="fingerprint_v2",
        prompt_version="abcd1234",
    )

    # Clean transcript + balanced -> omits images
    c1 = ScriptedLLMClient([_sample_recipe_response("Lemon Cake")])
    await structure(clean_transcript, faces, c1, Settings(quality_profile="balanced"))
    assert not any(isinstance(p, ImagePart) for p in c1.requests[0].parts)

    # Explicit attach_images=True overrides and attaches images
    c2 = ScriptedLLMClient([_sample_recipe_response("Lemon Cake")])
    await structure(clean_transcript, faces, c2, Settings(quality_profile="balanced"), attach_images=True)
    assert any(isinstance(p, ImagePart) for p in c2.requests[0].parts)

    # [illegible] in transcript -> attaches images
    illeg_transcript = Transcript(
        faces=[FaceTranscript(face_index=0, text="Lemon Cake\n1 cup [illegible] sugar", confidence=0.93)],
        model="gemini-4-hydrogen",
        prompt_id="transcribe_handwritten_v1",
        prompt_version="abcd1234",
    )
    c3 = ScriptedLLMClient([_sample_recipe_response("Lemon Cake")])
    await structure(illeg_transcript, faces, c3, Settings(quality_profile="balanced"))
    assert any(isinstance(p, ImagePart) for p in c3.requests[0].parts)


@pytest.mark.asyncio
async def test_orchestrator_passes_session_fingerprints_for_stage5_reuse(tmp_path: Path) -> None:
    img = tmp_path / "card_orch.jpg"
    img.write_bytes(DUMMY_JPEG)

    fp = _make_fp(
        img.name,
        "9" * 64,
        image_path=str(img),
        role=CardRole.STANDALONE,
        title="Herb Scones",
        full_transcript="Herb Scones\n2 cups flour\n1. Bake at 400F.",
        ocr_confidence=0.95,
    )

    settings = Settings(quality_profile="economy")
    client = ScriptedLLMClient([_sample_recipe_response("Herb Scones")])
    session = PipelineSession(session_id="sess_reuse", settings=settings, mock_client=client)
    session.fingerprints = {fp.card_id: fp}

    agent = RecipeBoxerAgent(settings=settings)
    recipe = await agent._extract_single_recipe(session, ordered_fps=[fp])

    assert recipe is not None
    assert recipe.title == "Herb Scones"
    assert len(client.requests) == 1
    assert client.requests[0].stage == LLMStage.STRUCTURE
    assert not any(isinstance(p, ImagePart) for p in client.requests[0].parts)
