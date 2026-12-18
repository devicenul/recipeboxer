"""Focused pytest tests for Phase 1 Wave 1: Non-Recipe Triage (LIKELY_REJECT),
blank-card ink density, enriched /api/hitl/candidates, and duplicate-card approval guard.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from PIL import Image, ImageDraw

from recipeboxer.agent.orchestrator import RecipeBoxerAgent
from recipeboxer.agent.session import PipelineSession, SessionManager
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.api.app import create_app
from recipeboxer.correlation.engine import GroupingEngine, GroupingResult, _is_candidate_anchor
from recipeboxer.correlation.guards import is_likely_reject
from recipeboxer.extraction.transcribe import FaceTranscript, FaceTranscriptList
from recipeboxer.ingestion.scanner import ScannedCard
from recipeboxer.models.correlation import (
    CorrelationProposal,
    PairEvidence,
    SetVerification,
)
from recipeboxer.models.domain import (
    BoundaryText,
    CardRole,
    PaperColorInfo,
    VisualFingerprint,
)
from recipeboxer.models.features import PixelFeatures
from recipeboxer.models.hitl import CardSequenceApproval, CorrelationCandidate, HITLDecision
from recipeboxer.models.pipeline import PipelineState
from recipeboxer.models.recipe import RecipeSchema
from recipeboxer.storage.cache import FingerprintCache
from recipeboxer.storage.session_store import SessionStore
from recipeboxer.vision.fingerprint import FingerprintV2Response, GeminiVisualExtractor
from recipeboxer.vision.pixel_features import clear_stain_cache, compute_pixel_features


class _InMemoryImages:
    def __init__(self, data: dict[str, bytes] | None = None) -> None:
        self.data = data or {}

    def get(self, card_id: str) -> bytes:
        return self.data.get(card_id, b"")


def _make_fp(
    card_id: str,
    *,
    role: CardRole = CardRole.UNKNOWN,
    visible_title: str | None = None,
    first_lines: list[str] | None = None,
    last_lines: list[str] | None = None,
    degraded: bool = False,
    content_category: str | None = None,
    non_recipe_confidence: float = 0.0,
    text_cut_off_start: bool | None = None,
    text_cut_off_end: bool | None = None,
    looks_like_back: bool | None = None,
    pixel: PixelFeatures | None = None,
    paper_lab: tuple[float, float, float] = (95.0, 0.0, 2.0),
) -> VisualFingerprint:
    fl = first_lines or []
    ll = last_lines or []
    return VisualFingerprint(
        card_id=card_id,
        image_path=f"/fake/{card_id}.jpg",
        sha256_hash=card_id.ljust(64, "0")[:64],
        role=role,
        visible_title=visible_title,
        first_lines=fl,
        last_lines=ll,
        degraded=degraded,
        content_category=content_category,
        non_recipe_confidence=non_recipe_confidence,
        text_cut_off_start=text_cut_off_start,
        text_cut_off_end=text_cut_off_end,
        looks_like_back=looks_like_back,
        pixel=pixel,
        paper_color=PaperColorInfo(lab_l=paper_lab[0], lab_a=paper_lab[1], lab_b=paper_lab[2]),
        boundary_text=BoundaryText(
            first_line=fl[0] if fl else "",
            last_line=ll[-1] if ll else "",
            is_cut_off_mid_sentence=bool(text_cut_off_end),
        ),
    )


def _valid_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 80), color=(248, 244, 232)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def api_manager() -> SessionManager:
    return SessionManager()


@pytest.fixture
def api_store(tmp_path: Path) -> SessionStore:
    return SessionStore(db_path=tmp_path / "wave1_api.db")


@pytest_asyncio.fixture
async def api_client(
    api_manager: SessionManager, api_store: SessionStore
) -> AsyncGenerator[httpx.AsyncClient, None]:
    app = create_app(session_manager=api_manager, session_store=api_store)
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# ---------------------------------------------------------------------------
# 1. Blank-Card Pixel Feature (ink_density)
# ---------------------------------------------------------------------------

class TestBlankCardPixelFeature:
    def teardown_method(self) -> None:
        clear_stain_cache()

    def test_pixel_features_ink_density_optional_backward_compatible(self) -> None:
        px = PixelFeatures(paper_lab=(95.0, 0.0, 2.0))
        assert px.ink_density is None

    def test_blank_card_has_near_zero_ink_density(self) -> None:
        blank_img = Image.new("RGB", (600, 400), color=(248, 245, 236))
        px = compute_pixel_features(blank_img)
        assert px.ink_density is not None
        assert px.ink_density < 0.005

    def test_text_card_has_higher_ink_density(self) -> None:
        card_img = Image.new("RGB", (600, 400), color=(248, 245, 236))
        draw = ImageDraw.Draw(card_img)
        for y in range(40, 340, 30):
            draw.text((40, y), "2 cups flour, 1 cup sugar, bake at 350F for 25 min", fill=(20, 20, 30))
        px = compute_pixel_features(card_img)
        assert px.ink_density is not None
        assert px.ink_density >= 0.005


# ---------------------------------------------------------------------------
# 2. Fingerprint v2 Non-Recipe Classification & Offline Degraded Guarantee
# ---------------------------------------------------------------------------

class TestFingerprintNonRecipeFields:
    @pytest.mark.asyncio
    async def test_fingerprint_v2_maps_content_category_and_confidence(self, tmp_path: Path) -> None:
        img_path = tmp_path / "ad_card.jpg"
        Image.new("RGB", (300, 200), color=(250, 248, 235)).save(img_path)

        resp = FingerprintV2Response(
            visible_title="Save 50 Cents on Crisco",
            first_lines=["Save 50 Cents on Crisco"],
            last_lines=["Expires Dec 31"],
            role=CardRole.UNKNOWN,
            role_confidence=0.95,
            content_category="advertisement",
            non_recipe_confidence=0.92,
        )
        client = ScriptedLLMClient([resp])
        extractor = GeminiVisualExtractor(llm_client=client)
        fp = await extractor.extract(img_path)

        assert fp.degraded is False
        assert fp.content_category == "advertisement"
        assert fp.non_recipe_confidence == pytest.approx(0.92)

    @pytest.mark.asyncio
    async def test_offline_degraded_fingerprint_keeps_zero_non_recipe_confidence(self, tmp_path: Path) -> None:
        img_path = tmp_path / "offline_card.jpg"
        Image.new("RGB", (300, 200), color=(250, 248, 235)).save(img_path)

        extractor = GeminiVisualExtractor(api_key=None)
        fp = await extractor.extract(img_path)

        assert fp.degraded is True
        assert fp.non_recipe_confidence == 0.0
        assert fp.content_category is None


# ---------------------------------------------------------------------------
# 3. is_likely_reject Guard
# ---------------------------------------------------------------------------

class TestIsLikelyRejectGuard:
    @pytest.mark.parametrize("category", ["blank", "advertisement", "personal_non_recipe", "divider"])
    def test_rejects_high_confidence_non_recipe_categories(self, category: str) -> None:
        fp = _make_fp(
            f"card_{category}",
            content_category=category,
            non_recipe_confidence=0.75,
        )
        assert is_likely_reject(fp) is True

    @pytest.mark.parametrize("category", ["blank", "advertisement", "personal_non_recipe", "divider"])
    def test_does_not_reject_below_confidence_threshold(self, category: str) -> None:
        fp = _make_fp(
            f"card_low_{category}",
            content_category=category,
            non_recipe_confidence=0.74,
        )
        assert is_likely_reject(fp) is False

    def test_deterministic_blank_card_via_pixel_ink_density(self) -> None:
        blank_px = PixelFeatures(paper_lab=(95.0, 0.0, 1.0), ink_density=0.001)
        fp_blank = _make_fp("blank_1", pixel=blank_px)
        assert is_likely_reject(fp_blank) is True

        # Passing px explicitly also works
        fp_no_px = _make_fp("blank_2")
        assert is_likely_reject(fp_no_px, px=blank_px) is True

        # Any visible text prevents deterministic blank rejection
        fp_with_title = _make_fp("title_only", visible_title="Lemon Curd", pixel=blank_px)
        assert is_likely_reject(fp_with_title) is False

        fp_with_line = _make_fp("line_only", first_lines=["1/2 tsp salt"], pixel=blank_px)
        assert is_likely_reject(fp_with_line) is False

    def test_never_rejects_degraded_continuation_or_cutoff_cards(self) -> None:
        blank_px = PixelFeatures(paper_lab=(95.0, 0.0, 1.0), ink_density=0.0)

        # Degraded card must NEVER be rejected even with blank category or zero ink
        fp_deg = _make_fp(
            "deg_blank",
            degraded=True,
            content_category="blank",
            non_recipe_confidence=0.99,
            pixel=blank_px,
        )
        assert is_likely_reject(fp_deg) is False

        # continuation_or_note must NEVER be rejected
        fp_cont = _make_fp(
            "cont_note",
            content_category="continuation_or_note",
            non_recipe_confidence=0.95,
            pixel=blank_px,
        )
        assert is_likely_reject(fp_cont) is False

        # Cards with text_cut_off_start or text_cut_off_end must NEVER be rejected
        fp_cut_start = _make_fp(
            "cut_start",
            content_category="personal_non_recipe",
            non_recipe_confidence=0.95,
            text_cut_off_start=True,
        )
        assert is_likely_reject(fp_cut_start) is False

        fp_cut_end = _make_fp(
            "cut_end",
            content_category="advertisement",
            non_recipe_confidence=0.95,
            text_cut_off_end=True,
        )
        assert is_likely_reject(fp_cut_end) is False


# ---------------------------------------------------------------------------
# 4. GroupingEngine Anchor Skip & LIKELY_REJECT Emission
# ---------------------------------------------------------------------------

class TestEngineLikelyRejectEmission:
    def test_is_candidate_anchor_skips_likely_reject(self) -> None:
        fp_blank = _make_fp("blank_anchor", content_category="blank", non_recipe_confidence=0.95)
        fp_front = _make_fp("recipe_anchor", role=CardRole.SEQUENCE_START, visible_title="Pie", content_category="recipe")
        assert _is_candidate_anchor(fp_blank) is False
        assert _is_candidate_anchor(fp_front) is True

    @pytest.mark.asyncio
    async def test_engine_skips_verifier_for_likely_reject_and_emits_likely_reject(self) -> None:
        fp_front = _make_fp(
            "c_front",
            role=CardRole.SEQUENCE_START,
            visible_title="Berry Pie",
            first_lines=["Berry Pie", "2 cups berries"],
            last_lines=["Bake crust"],
            content_category="recipe",
        )
        fp_back = _make_fp(
            "c_back",
            role=CardRole.SEQUENCE_CONTINUATION,
            first_lines=["Cool before slicing."],
            last_lines=["Serve chilled."],
            content_category="continuation_or_note",
            looks_like_back=True,
        )
        fp_blank = _make_fp(
            "c_blank",
            role=CardRole.UNKNOWN,
            content_category="blank",
            non_recipe_confidence=0.98,
            pixel=PixelFeatures(paper_lab=(95.0, 0.0, 2.0), ink_density=0.0005),
        )

        # Only 1 SetVerification call expected (for c_front); c_blank must be skipped as anchor
        ver_resp = SetVerification(
            anchor="c_front",
            continuations=["c_back"],
            rejected=["c_blank"],
            evidence_quotes=["Cool before slicing."],
            confidence=0.92,
            model="gemini-3.8-flash",
            prompt_id="set_verify_v1",
            prompt_version="v1",
        )
        client = ScriptedLLMClient([ver_resp])
        engine = GroupingEngine()
        result = await engine.group(
            [fp_front, fp_back, fp_blank],
            _InMemoryImages({"c_front": b"a", "c_back": b"b", "c_blank": b"c"}),
            llm_client=client,
        )

        assert len(client.requests) == 1
        assert ["c_front", "c_back"] in result.chains
        assert ["c_blank"] in result.chains

        props_by_first = {tuple(p.ordered_card_ids): p for p in result.proposals}
        assert props_by_first[("c_blank",)].recommended_action == "LIKELY_REJECT"
        assert props_by_first[("c_front", "c_back")].recommended_action == "PAIR"

    @pytest.mark.asyncio
    async def test_single_card_likely_reject_emission(self) -> None:
        fp_div = _make_fp(
            "div_1",
            role=CardRole.UNKNOWN,
            visible_title="Desserts",
            content_category="divider",
            non_recipe_confidence=0.90,
        )
        engine = GroupingEngine()
        result = await engine.group([fp_div], _InMemoryImages({"div_1": b"x"}), llm_client=ScriptedLLMClient([]))
        assert len(result.proposals) == 1
        assert result.proposals[0].recommended_action == "LIKELY_REJECT"


# ---------------------------------------------------------------------------
# 5. Enriched /api/hitl/candidates Endpoint
# ---------------------------------------------------------------------------

class TestEnrichedHitlCandidates:
    @pytest.mark.asyncio
    async def test_candidates_enriched_fields_sorting_and_cached_scores(
        self, api_client: httpx.AsyncClient, api_manager: SessionManager
    ) -> None:
        sid = "sess_enriched_cands"
        session = api_manager.create_session(session_id=sid)
        session.state = PipelineState.HITL_PENDING

        fp_anchor = _make_fp("anchor", role=CardRole.SEQUENCE_START, visible_title="Apple Crisp", content_category="recipe")
        fp_paired = _make_fp("paired_other", role=CardRole.SEQUENCE_CONTINUATION, content_category="continuation_or_note")
        fp_free = _make_fp("free_cand", role=CardRole.SEQUENCE_CONTINUATION, content_category="continuation_or_note")
        fp_blank = _make_fp(
            "blank_cand",
            role=CardRole.UNKNOWN,
            content_category="blank",
            non_recipe_confidence=0.95,
            pixel=PixelFeatures(paper_lab=(95.0, 0.0, 2.0), ink_density=0.0),
        )
        session.fingerprints = {
            "anchor": fp_anchor,
            "paired_other": fp_paired,
            "free_cand": fp_free,
            "blank_cand": fp_blank,
        }
        session.proposals = [
            CorrelationProposal(
                proposal_id="prop_anchor",
                ordered_card_ids=["anchor"],
                recommended_action="STANDALONE",
            ),
            CorrelationProposal(
                proposal_id="prop_group2",
                ordered_card_ids=["other_front", "paired_other"],
                recommended_action="PAIR",
            ),
            CorrelationProposal(
                proposal_id="prop_blank",
                ordered_card_ids=["blank_cand"],
                recommended_action="LIKELY_REJECT",
            ),
        ]
        # Cached GroupingEngine scores: free_cand=0.88, paired_other=0.41, blank_cand=0.99 (high raw score, still demoted!)
        session.grouping_result = GroupingResult(
            chains=[["anchor"], ["other_front", "paired_other"], ["free_cand"], ["blank_cand"]],
            proposals=session.proposals,
            evidence=[
                PairEvidence(a="anchor", b="free_cand", p_link=0.88),
                PairEvidence(a="anchor", b="paired_other", p_link=0.41),
                PairEvidence(a="anchor", b="blank_cand", p_link=0.99, gate="nonrecipe"),
            ],
            verifications=[
                SetVerification(
                    anchor="anchor",
                    continuations=["free_cand"],
                    rejected=["paired_other"],
                    evidence_quotes=["Sprinkle streusel on top"],
                    confidence=0.91,
                    model="gemini-3.8-flash",
                    prompt_id="set_verify_v1",
                    prompt_version="v1",
                )
            ],
        )

        res = await api_client.get(f"/api/hitl/candidates?session_id={sid}&card_id=anchor")
        assert res.status_code == 200
        data = res.json()
        cands = data["candidates"]
        assert [c["candidate_card_id"] for c in cands] == ["free_cand", "paired_other", "blank_cand"]

        by_id = {c["candidate_card_id"]: c for c in cands}

        # Cached GroupingEngine scores preferred over legacy heuristic distance
        assert by_id["free_cand"]["score"] == pytest.approx(0.88)
        assert by_id["free_cand"]["semantic_score"] == pytest.approx(0.91)
        assert by_id["free_cand"]["current_proposal_id"] is None
        assert by_id["free_cand"]["current_group_size"] == 1
        assert by_id["free_cand"]["likely_reject"] is False
        assert by_id["free_cand"]["content_category"] == "continuation_or_note"

        assert by_id["paired_other"]["score"] == pytest.approx(0.41)
        assert by_id["paired_other"]["current_proposal_id"] == "prop_group2"
        assert by_id["paired_other"]["current_group_size"] == 2
        assert by_id["paired_other"]["likely_reject"] is False

        # likely_reject candidate sorted at the end despite higher raw p_link=0.99
        assert by_id["blank_cand"]["likely_reject"] is True
        assert by_id["blank_cand"]["content_category"] == "blank"
        assert by_id["blank_cand"]["current_proposal_id"] == "prop_blank"
        assert by_id["blank_cand"]["current_group_size"] == 1


# ---------------------------------------------------------------------------
# 6. Duplicate-Card Approval Guard
# ---------------------------------------------------------------------------

class TestDuplicateCardApprovalGuard:
    @pytest.mark.asyncio
    async def test_approve_hitl_rejects_duplicate_card_across_non_rejected_approvals(
        self, api_client: httpx.AsyncClient, api_manager: SessionManager
    ) -> None:
        sid = "sess_dup_guard"
        session = api_manager.create_session(session_id=sid)
        session.state = PipelineState.HITL_PENDING

        payload = {
            "session_id": sid,
            "approvals": [
                {
                    "proposal_id": "prop_1",
                    "ordered_card_ids": ["card_a", "card_b"],
                    "decision": "APPROVE",
                },
                {
                    "proposal_id": "prop_2",
                    "ordered_card_ids": ["card_b"],
                    "decision": "STANDALONE",
                },
            ],
            "continue_pipeline": False,
        }
        res = await api_client.post("/api/hitl/approve", json=payload)
        assert res.status_code == 400
        assert "card_b" in res.json()["detail"]

    @pytest.mark.asyncio
    async def test_approve_hitl_allows_same_card_if_one_approval_is_rejected(
        self, api_client: httpx.AsyncClient, api_manager: SessionManager
    ) -> None:
        sid = "sess_dup_rejected_ok"
        session = api_manager.create_session(session_id=sid)
        session.state = PipelineState.HITL_PENDING

        payload = {
            "session_id": sid,
            "approvals": [
                {
                    "proposal_id": "prop_1",
                    "ordered_card_ids": ["card_a", "card_b"],
                    "decision": "OVERRIDE",
                },
                {
                    "proposal_id": "prop_2",
                    "ordered_card_ids": ["card_b"],
                    "decision": "REJECT",
                    "is_rejected": True,
                },
            ],
            "continue_pipeline": False,
        }
        res = await api_client.post("/api/hitl/approve", json=payload)
        assert res.status_code == 200

    @pytest.mark.asyncio
    async def test_orchestrator_deduplicates_overlapping_approvals_before_extraction(
        self, tmp_path: Path
    ) -> None:
        img_a = tmp_path / "card_a.jpg"
        img_b = tmp_path / "card_b.jpg"
        jpeg = _valid_jpeg_bytes()
        img_a.write_bytes(jpeg)
        img_b.write_bytes(jpeg)

        fp_a = _make_fp("card_a", role=CardRole.SEQUENCE_START, visible_title="Sugar Cookies")
        fp_a.image_path = str(img_a)
        fp_b = _make_fp("card_b", role=CardRole.SEQUENCE_CONTINUATION)
        fp_b.image_path = str(img_b)

        transcript = FaceTranscriptList(
            faces=[FaceTranscript(face_index=0, text="Sugar Cookies\n1 cup sugar\nBake 10m.")]
        )
        recipe = RecipeSchema(
            recipe_id="rec_sugar",
            title="Sugar Cookies",
            ingredients=["1 cup sugar"],
            directions=["Bake 10m."],
        )
        # Only 1 recipe extraction should run (2 LLM calls: transcribe + structure), NOT 2!
        client = ScriptedLLMClient([transcript, recipe])
        cache = FingerprintCache(":memory:")

        session = PipelineSession(
            session_id="sess_orch_dedup",
            cache=cache,
            config={"scans_dir": str(tmp_path), "auto_approve": False},
            mock_client=client,
        )
        session.cards = [
            ScannedCard(card_id="card_a", file_path=img_a, sha256_hash="a" * 64),
            ScannedCard(card_id="card_b", file_path=img_b, sha256_hash="b" * 64),
        ]
        session.fingerprints = {"card_a": fp_a, "card_b": fp_b}
        session.proposals = [
            CorrelationProposal(proposal_id="p_b", ordered_card_ids=["card_b"], recommended_action="STANDALONE"),
            CorrelationProposal(proposal_id="p_ab", ordered_card_ids=["card_a", "card_b"], recommended_action="PAIR"),
        ]

        # Simulate stale un-detached approval + OVERRIDE sharing card_b
        async def _submit_when_paused() -> None:
            for _ in range(100):
                if session.state == PipelineState.HITL_PENDING:
                    session.submit_approval(
                        approvals=[
                            CardSequenceApproval(
                                proposal_id="p_b",
                                ordered_card_ids=["card_b"],
                                decision=HITLDecision.APPROVE,
                            ),
                            CardSequenceApproval(
                                proposal_id="p_ab",
                                ordered_card_ids=["card_a", "card_b"],
                                decision=HITLDecision.OVERRIDE,
                            ),
                        ]
                    )
                    return
                import asyncio
                await asyncio.sleep(0.01)

        import asyncio
        agent = RecipeBoxerAgent(cache=cache)
        await asyncio.gather(agent.run_pipeline(session), _submit_when_paused())

        assert session.state == PipelineState.COMPLETED
        assert len(session.recipes) == 1
        assert session.recipes[0].card_ids == ["card_a", "card_b"]
