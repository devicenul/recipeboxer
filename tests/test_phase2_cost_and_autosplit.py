"""Offline tests for Phase 2: LIKELY_REJECT skip, headless multi-recipe auto-split,
Stage 5 batching, is_batch ledger auditability, upfront reuse, and thinking budgets.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from unittest.mock import AsyncMock

import numpy as np
import pytest
from PIL import Image

from evals.metrics.ops import summarize_ledger
from recipeboxer.agent.orchestrator import RecipeBoxerAgent, build_auto_approvals
from recipeboxer.agent.session import PipelineSession
from recipeboxer.ai.batch import GeminiBatchRunner
from recipeboxer.ai.client import (
    GenAIClient,
    ImagePart,
    LLMClient,
    LLMRequest,
    LLMResponse,
    LLMStage,
    TextPart,
    UsageTokens,
)
from recipeboxer.ai.cost import CostLedger, ModelPrice, PriceTable
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.config import Settings
from recipeboxer.correlation.engine import GroupingEngine, GroupingResult
from recipeboxer.correlation.semantic import SetVerificationResponse, SetVerifier
from recipeboxer.extraction.consistency import self_consistency
from recipeboxer.extraction.grounding import GroundingBatchResponse, ground
from recipeboxer.extraction.image_prep import PreparedFace
from recipeboxer.extraction.pipeline import ExtractionBatchItem, ExtractionPipeline
from recipeboxer.extraction.repair import validate_and_repair
from recipeboxer.extraction.structure import structure
from recipeboxer.extraction.transcribe import FaceTranscript, FaceTranscriptList, Transcript, transcribe
from recipeboxer.headless import run_headless_analysis
from recipeboxer.ingestion.scanner import ScannedCard
from recipeboxer.models.correlation import CorrelationProposal
from recipeboxer.models.domain import CardRegion, CardRole, PaperColorInfo, VisualFingerprint
from recipeboxer.models.failures import ExtractionUnavailable, FailureReason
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


def _make_card_image(path: Path, color: tuple[int, int, int] = (245, 240, 228)) -> str:
    Image.new("RGB", (120, 90), color=color).save(path, format="JPEG")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_split_page_image(path: Path, width: int = 200, height: int = 300) -> str:
    im = Image.new("RGB", (width, height), (235, 50, 50))
    im.paste(Image.new("RGB", (width, height // 2), (45, 70, 235)), (0, height // 2))
    im.save(path, format="JPEG")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _recipe_resp(title: str, *, include_ing: bool = True) -> RecipeStructureResponse:
    return RecipeStructureResponse(
        title=title,
        sections=[
            {
                "name": None,
                "ingredients": (
                    [{"original_text": "1 cup flour", "quantity": "1", "unit": "cup", "item": "flour", "source_face": 0}]
                    if include_ing
                    else []
                ),
                "steps": [{"original_text": "1. Bake 20 mins.", "text": "Bake 20 mins.", "source_face": 0}],
            }
        ],
    )


class _RoutingStubClient(LLMClient):
    """Offline LLMClient stub supporting both generate() and generate_batch()."""

    def __init__(
        self,
        *,
        use_batch_api: bool = True,
        handler: Any = None,
        batch_handler: Any = None,
    ) -> None:
        self.use_batch_api = use_batch_api
        self._handler = handler
        self._batch_handler = batch_handler
        self.generate_calls: List[LLMRequest] = []
        self.generate_batch_calls: List[List[LLMRequest]] = []

    async def generate(self, request: LLMRequest) -> LLMResponse[Any]:
        self.generate_calls.append(request)
        payload = self._handler(request)
        if isinstance(payload, Exception):
            raise payload
        if isinstance(payload, LLMResponse):
            return payload
        return LLMResponse(
            parsed=payload,
            raw_text="",
            usage=UsageTokens(input_tokens=100, output_tokens=50, thinking_tokens=10, total_tokens=160),
            model=request.model,
            latency_ms=2.0,
        )

    async def generate_batch(
        self,
        requests: Sequence[LLMRequest],
        *,
        max_concurrency: Optional[int] = None,
        allow_partial_errors: bool = False,
    ) -> List[Any]:
        reqs = list(requests)
        self.generate_batch_calls.append(reqs)
        if not self.use_batch_api:
            return await super().generate_batch(
                reqs, max_concurrency=max_concurrency, allow_partial_errors=allow_partial_errors
            )
        out: List[Any] = []
        for idx, req in enumerate(reqs):
            payload = self._batch_handler(req, idx) if self._batch_handler else self._handler(req)
            if isinstance(payload, Exception):
                if allow_partial_errors:
                    out.append(payload)
                    continue
                raise payload
            if isinstance(payload, LLMResponse):
                out.append(payload)
            else:
                out.append(
                    LLMResponse(
                        parsed=payload,
                        raw_text="",
                        usage=UsageTokens(input_tokens=100, output_tokens=50, thinking_tokens=10, total_tokens=160),
                        model=req.model,
                        latency_ms=2.0,
                    )
                )
        return out


# ---------------------------------------------------------------------------
# 1. Skip LIKELY_REJECT under auto_approve=True & preserve under HITL
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_headless_skips_likely_reject_and_routes_to_unassigned(tmp_path: Path) -> None:
    rec_path = tmp_path / "01_recipe.jpg"
    ad_path = tmp_path / "02_ad.jpg"
    _make_card_image(rec_path, (250, 245, 230))
    _make_card_image(ad_path, (220, 235, 250))

    def _handle(req: LLMRequest) -> Any:
        if req.stage == LLMStage.FINGERPRINT:
            img_bytes = next(p.data for p in req.parts if isinstance(p, ImagePart))
            if img_bytes == rec_path.read_bytes():
                return FingerprintV2Response(
                    visible_title="Oatmeal Cookies",
                    first_lines=["Oatmeal Cookies", "1 cup oats"],
                    last_lines=["Bake 12 mins."],
                    role=CardRole.STANDALONE,
                    content_category="recipe",
                    non_recipe_confidence=0.0,
                    full_transcript="Oatmeal Cookies\n1 cup oats\n1. Bake 12 mins.",
                    ocr_confidence=0.92,
                )
            return FingerprintV2Response(
                visible_title=None,
                first_lines=["Buy Super Flour Today!"],
                last_lines=["Coupon valid until 1955."],
                role=CardRole.UNKNOWN,
                content_category="advertisement",
                non_recipe_confidence=0.95,
                full_transcript="Buy Super Flour Today!\nCoupon valid until 1955.",
                ocr_confidence=0.95,
            )
        if req.stage == LLMStage.STRUCTURE:
            return _recipe_resp("Oatmeal Cookies")
        if req.stage == LLMStage.GROUNDING:
            return GroundingBatchResponse(checks=[])
        if req.stage == LLMStage.SET_VERIFY:
            return SetVerificationResponse(continuations=[], rejected=[], confidence=0.9)
        raise AssertionError(f"Unexpected stage {req.stage}")

    client = _RoutingStubClient(use_batch_api=False, handler=_handle)
    out_file = tmp_path / "out.json"
    res = await run_headless_analysis(
        input_dir=tmp_path,
        out_file=out_file,
        auto_approve=True,
        profile="economy",
        injected_client=client,
    )

    assert res["status"] == "ok"
    assert len(res["recipes"]) == 1
    assert res["recipes"][0]["image_ids"] == ["01_recipe.jpg"]
    assert res["unassigned_image_ids"] == ["02_ad.jpg"]

    # Zero Stage 5 calls on the rejected ad card, and upfront reuse skipped TRANSCRIBE on recipe card
    assert [r.stage for r in client.generate_calls if r.stage in (LLMStage.TRANSCRIBE, LLMStage.STRUCTURE)] == [
        LLMStage.STRUCTURE
    ]


@pytest.mark.asyncio
async def test_headless_all_likely_reject_returns_status_ok(tmp_path: Path) -> None:
    ad_path = tmp_path / "01_ad.jpg"
    _make_card_image(ad_path)

    def _handle(req: LLMRequest) -> Any:
        assert req.stage == LLMStage.FINGERPRINT
        return FingerprintV2Response(
            visible_title=None,
            first_lines=["Hardware Store Coupon"],
            role=CardRole.UNKNOWN,
            content_category="advertisement",
            non_recipe_confidence=0.97,
            full_transcript="Hardware Store Coupon",
            ocr_confidence=0.96,
        )

    client = _RoutingStubClient(use_batch_api=False, handler=_handle)
    res = await run_headless_analysis(
        input_dir=tmp_path,
        auto_approve=True,
        profile="economy",
        injected_client=client,
    )
    assert res["status"] == "ok"
    assert res["recipes"] == []
    assert res["unassigned_image_ids"] == ["01_ad.jpg"]


@pytest.mark.asyncio
async def test_interactive_hitl_still_surfaces_likely_reject_when_auto_approve_false(tmp_path: Path) -> None:
    ad_path = tmp_path / "ad_only.jpg"
    sha = _make_card_image(ad_path)
    fp = VisualFingerprint(
        card_id="ad_only.jpg",
        image_path=str(ad_path),
        sha256_hash=sha,
        role=CardRole.UNKNOWN,
        content_category="advertisement",
        non_recipe_confidence=0.96,
    )
    session = PipelineSession(
        session_id="sess_hitl_keep",
        settings=Settings(quality_profile="economy"),
        config={"scans_dir": str(tmp_path), "auto_approve": False},
        mock_client=_RoutingStubClient(use_batch_api=False, handler=lambda r: _recipe_resp("x")),
    )
    session.cards = [ScannedCard(card_id="ad_only.jpg", file_path=ad_path, sha256_hash=sha)]
    session.fingerprints = {"ad_only.jpg": fp}
    session.proposals = [
        CorrelationProposal(
            proposal_id="p_ad",
            ordered_card_ids=["ad_only.jpg"],
            recommended_action="LIKELY_REJECT",
        )
    ]

    agent = RecipeBoxerAgent(settings=Settings(quality_profile="economy"), cache=FingerprintCache(":memory:"))

    async def _cancel_at_hitl() -> None:
        for _ in range(100):
            if session.state == PipelineState.HITL_PENDING:
                assert any(
                    it.proposal and it.proposal.recommended_action == "LIKELY_REJECT"
                    for it in session.hitl_queue
                )
                session.cancel()
                return
            await asyncio.sleep(0.01)

    await asyncio.gather(agent.run_pipeline(session), _cancel_at_hitl())
    assert session.state == PipelineState.CANCELLED


# ---------------------------------------------------------------------------
# 2. Headless Multi-Recipe Auto-Split (proposed_regions & visible_titles fallback)
# ---------------------------------------------------------------------------


def test_fingerprint_v2_prompt_mentions_proposed_regions() -> None:
    assert "proposed_regions" in get_prompt("fingerprint_v2").text


@pytest.mark.asyncio
async def test_headless_auto_splits_multi_recipe_with_proposed_regions(tmp_path: Path) -> None:
    page_path = tmp_path / "split_page.jpg"
    sha = _make_split_page_image(page_path)

    def _handle(req: LLMRequest) -> Any:
        if req.stage == LLMStage.FINGERPRINT:
            return FingerprintV2Response(
                visible_title="Top Berry Pie",
                first_lines=["Top Berry Pie"],
                last_lines=["Bottom Apple Tart"],
                role=CardRole.STANDALONE,
                content_category="recipe",
                full_transcript="Top Berry Pie\n1 cup berries\n\nBottom Apple Tart\n2 cups apples",
                ocr_confidence=0.95,
                contains_multiple_recipes=True,
                recipe_count_estimate=2,
                visible_titles=["Top Berry Pie", "Bottom Apple Tart"],
                proposed_regions=[
                    {"region_id": "r_top", "bbox": [0.0, 0.0, 0.45, 1.0], "label": "Top Berry Pie"},
                    {"region_id": "r_bot", "bbox": [0.55, 0.0, 1.0, 1.0], "label": "Bottom Apple Tart"},
                ],
            )
        if req.stage == LLMStage.TRANSCRIBE:
            img_part = next(p for p in req.parts if isinstance(p, ImagePart))
            with Image.open(io.BytesIO(img_part.data)) as im:
                arr = np.array(im.convert("RGB"))
            if arr[:, :, 0].mean() > arr[:, :, 2].mean():
                return FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Top Berry Pie\n1 cup berries", confidence=0.95)])
            return FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Bottom Apple Tart\n2 cups apples", confidence=0.95)])
        if req.stage == LLMStage.STRUCTURE:
            text_blob = "\n".join(p.text for p in req.parts if isinstance(p, TextPart))
            if "Top Berry Pie" in text_blob:
                return _recipe_resp("Top Berry Pie")
            return _recipe_resp("Bottom Apple Tart")
        raise AssertionError(f"Unexpected stage {req.stage}")

    client = _RoutingStubClient(use_batch_api=False, handler=_handle)
    res = await run_headless_analysis(
        input_dir=tmp_path,
        auto_approve=True,
        profile="economy",
        injected_client=client,
    )

    assert res["status"] == "ok"
    assert len(res["recipes"]) == 2
    by_title = {r["recipe"]["title"]: r for r in res["recipes"]}
    assert set(by_title.keys()) == {"Top Berry Pie", "Bottom Apple Tart"}
    assert by_title["Top Berry Pie"]["image_ids"] == ["split_page.jpg"]
    assert by_title["Bottom Apple Tart"]["image_ids"] == ["split_page.jpg"]
    assert by_title["Top Berry Pie"]["recipe"]["card_regions"][0]["region_id"] == "r_top"
    assert by_title["Bottom Apple Tart"]["recipe"]["card_regions"][0]["region_id"] == "r_bot"

    trans_reqs = [r for r in client.generate_calls if r.stage == LLMStage.TRANSCRIBE]
    assert len(trans_reqs) == 2
    assert any("Top Berry Pie" in p.text for p in trans_reqs[0].parts if isinstance(p, TextPart))
    assert any("Bottom Apple Tart" in p.text for p in trans_reqs[1].parts if isinstance(p, TextPart))


@pytest.mark.asyncio
async def test_auto_split_falls_back_to_visible_titles_when_bboxes_invalid(tmp_path: Path) -> None:
    page_path = tmp_path / "titles_only.jpg"
    sha = _make_split_page_image(page_path)
    fp = VisualFingerprint(
        card_id="titles_only.jpg",
        image_path=str(page_path),
        sha256_hash=sha,
        role=CardRole.STANDALONE,
        full_transcript="Recipe A\n1 egg\n\nRecipe B\n2 eggs",
        ocr_confidence=0.94,
        contains_multiple_recipes=True,
        recipe_count_estimate=2,
        visible_titles=["Recipe A", "Recipe B"],
        proposed_regions=[
            # Degenerate / out-of-bounds bboxes should be rejected, triggering visible_titles fallback
            CardRegion(region_id="bad_1", parent_card_id="titles_only.jpg", bbox=(0.0, 0.0, 0.01, 1.0)),
            CardRegion(region_id="bad_2", parent_card_id="titles_only.jpg", bbox=(0.9, 0.0, 0.5, 1.0)),
        ],
    )
    prop_multi = CorrelationProposal(
        proposal_id="p_page",
        ordered_card_ids=["titles_only.jpg"],
        recommended_action="STANDALONE",
    )
    prop_chain = CorrelationProposal(
        proposal_id="p_chain",
        ordered_card_ids=["titles_only.jpg", "other_back.jpg"],
        recommended_action="PAIR",
    )

    approvals, skipped = build_auto_approvals([prop_multi], {"titles_only.jpg": fp})
    assert skipped == []
    assert len(approvals) == 2
    assert [a.regions[0].label for a in approvals] == ["Recipe A", "Recipe B"]
    assert all(a.regions[0].bbox is None for a in approvals)

    # Multi-card chains are never shattered by single-card auto-split (title-only fallback emits no extras)
    chain_approvals, _ = build_auto_approvals([prop_chain], {"titles_only.jpg": fp})
    assert len(chain_approvals) == 1
    assert chain_approvals[0].ordered_card_ids == ["titles_only.jpg", "other_back.jpg"]


def test_multi_card_chain_preserves_chain_and_splits_explicit_bbox_spreads() -> None:
    fp1 = VisualFingerprint(
        card_id="spread_1.jpg",
        image_path="/tmp/spread_1.jpg",
        sha256_hash="sha1",
        role=CardRole.STANDALONE,
        contains_multiple_recipes=True,
        recipe_count_estimate=2,
        visible_titles=["Ham Loaf", "Baked Prune Whip"],
        proposed_regions=[
            CardRegion(region_id="r1", parent_card_id="spread_1.jpg", bbox=(0.0, 0.0, 0.5, 1.0), label="Ham Loaf"),
            CardRegion(region_id="r2", parent_card_id="spread_1.jpg", bbox=(0.5, 0.0, 1.0, 1.0), label="Baked Prune Whip"),
        ],
    )
    # Case 1: spread_2 starts with a complete titled recipe (NOT a continuation from spread_1)
    fp2_clean = VisualFingerprint(
        card_id="spread_2.jpg",
        image_path="/tmp/spread_2.jpg",
        sha256_hash="sha2",
        role=CardRole.STANDALONE,
        contains_multiple_recipes=True,
        recipe_count_estimate=2,
        visible_titles=["Soft Custard Sauce", "Chicken Salad"],
        proposed_regions=[
            CardRegion(region_id="r3", parent_card_id="spread_2.jpg", bbox=(0.0, 0.0, 0.5, 1.0), label="Soft Custard Sauce"),
            CardRegion(region_id="r4", parent_card_id="spread_2.jpg", bbox=(0.5, 0.0, 1.0, 1.0), label="Chicken Salad"),
        ],
    )
    prop_chain = CorrelationProposal(
        proposal_id="p_spreads",
        ordered_card_ids=["spread_1.jpg", "spread_2.jpg"],
        recommended_action="PAIR",
    )

    approvals, skipped = build_auto_approvals([prop_chain], {"spread_1.jpg": fp1, "spread_2.jpg": fp2_clean})
    assert skipped == []
    assert len(approvals) == 4
    # Chain approval is scoped strictly to spread_1's outgoing boundary region ('Baked Prune Whip')
    assert approvals[0].proposal_id == "p_spreads"
    assert approvals[0].ordered_card_ids == ["spread_1.jpg", "spread_2.jpg"]
    assert [r.label for r in approvals[0].regions] == ["Baked Prune Whip"]
    # Standalone single-page splits omit the consumed boundary region (zero duplicates)
    region_labels = [(a.ordered_card_ids, a.regions[0].label) for a in approvals[1:]]
    assert region_labels == [
        (["spread_1.jpg"], "Ham Loaf"),
        (["spread_2.jpg"], "Soft Custard Sauce"),
        (["spread_2.jpg"], "Chicken Salad"),
    ]

    # Case 2: spread_2 starts with an incoming continuation fragment
    fp2_cont = VisualFingerprint(
        card_id="spread_2.jpg",
        image_path="/tmp/spread_2.jpg",
        sha256_hash="sha2",
        role=CardRole.STANDALONE,
        text_cut_off_start=True,
        contains_multiple_recipes=True,
        recipe_count_estimate=3,
        visible_titles=["Soft Custard Sauce", "Chicken Salad"],
        proposed_regions=[
            CardRegion(region_id="r_top", parent_card_id="spread_2.jpg", bbox=(0.0, 0.0, 0.25, 1.0), label=""),
            CardRegion(region_id="r3", parent_card_id="spread_2.jpg", bbox=(0.25, 0.0, 0.6, 1.0), label="Soft Custard Sauce"),
            CardRegion(region_id="r4", parent_card_id="spread_2.jpg", bbox=(0.6, 0.0, 1.0, 1.0), label="Chicken Salad"),
        ],
    )
    approvals_cont, _ = build_auto_approvals([prop_chain], {"spread_1.jpg": fp1, "spread_2.jpg": fp2_cont})
    assert len(approvals_cont) == 4
    assert [(r.parent_card_id, r.region_id) for r in approvals_cont[0].regions] == [
        ("spread_1.jpg", "r2"),
        ("spread_2.jpg", "r_top"),
    ]
    assert [(a.ordered_card_ids, a.regions[0].label) for a in approvals_cont[1:]] == [
        (["spread_1.jpg"], "Ham Loaf"),
        (["spread_2.jpg"], "Soft Custard Sauce"),
        (["spread_2.jpg"], "Chicken Salad"),
    ]


# ---------------------------------------------------------------------------
# 3. is_batch Auditability, CostLedger & ops.py summarize_ledger
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_headless_ledger_serializes_is_batch_and_ops_summarizes_discount(tmp_path: Path) -> None:
    c1 = tmp_path / "c1.jpg"
    c2 = tmp_path / "c2.jpg"
    _make_card_image(c1, (250, 240, 220))
    _make_card_image(c2, (240, 250, 220))

    def _batch_handler(req: LLMRequest, _idx: int) -> Any:
        if req.stage == LLMStage.FINGERPRINT:
            return FingerprintV2Response(
                visible_title="Soup",
                role=CardRole.STANDALONE,
                content_category="recipe",
                full_transcript="Soup\n1 cup broth\n1. Simmer.",
                ocr_confidence=0.92,
            )
        if req.stage == LLMStage.SET_VERIFY:
            return SetVerificationResponse(continuations=[], rejected=[], confidence=0.9)
        if req.stage == LLMStage.STRUCTURE:
            return _recipe_resp("Soup")
        raise AssertionError(f"Unexpected batch stage {req.stage}")

    client = _RoutingStubClient(use_batch_api=True, handler=lambda r: _batch_handler(r, 0), batch_handler=_batch_handler)
    out_file = tmp_path / "out.json"
    res = await run_headless_analysis(
        input_dir=tmp_path,
        out_file=out_file,
        auto_approve=True,
        profile="economy",
        use_batch_api=True,
        injected_client=client,
    )
    assert res["status"] == "ok"
    calls = res["ledger"]["calls"]
    assert calls
    assert all(c["is_batch"] is True for c in calls)
    assert (tmp_path / "ledger.jsonl").exists()
    loaded = CostLedger.load_from_jsonl(tmp_path / "ledger.jsonl")
    assert all(c["is_batch"] is True for c in loaded["calls"])

    # Verify ops.py summarize_ledger applies batch_discount when pricing is given and aggregates cost_usd when None
    pricing = {
        "gemini-4-hydrogen": {
            "input_per_mtok": 2.0,
            "output_per_mtok": 10.0,
            "thinking_per_mtok": 10.0,
            "batch_discount": 0.5,
        }
    }
    ledger_mixed = {
        "calls": [
            {
                "stage": "FINGERPRINT",
                "model": "gemini-4-hydrogen",
                "input_tokens": 1_000_000,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "latency_ms": 10.0,
                "is_batch": True,
                "cost_usd": 1.0,
            },
            {
                "stage": "STRUCTURE",
                "model": "gemini-4-hydrogen",
                "input_tokens": 1_000_000,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "latency_ms": 20.0,
                "is_batch": False,
                "cost_usd": 2.0,
            },
        ]
    }
    s_with_price = summarize_ledger(ledger_mixed, pricing=pricing)
    assert s_with_price["batch_calls"] == 1
    assert s_with_price["realtime_calls"] == 1
    assert s_with_price["total_cost_usd"] == pytest.approx(3.0)
    assert s_with_price["by_stage"]["FINGERPRINT"]["batch_calls"] == 1
    assert s_with_price["by_stage"]["STRUCTURE"]["realtime_calls"] == 1

    s_from_calls = summarize_ledger(ledger_mixed, pricing=None)
    assert s_from_calls["total_cost_usd"] == pytest.approx(3.0)
    assert s_from_calls["by_stage"]["FINGERPRINT"]["cost_usd"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 4. Stage 5 Batching (TRANSCRIBE, STRUCTURE, CONSISTENCY) & Partial Error Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stage5_pipeline_run_batch_batches_transcribe_structure_and_consistency(
    tmp_path: Path,
) -> None:
    p1 = tmp_path / "dirty1.jpg"
    p2 = tmp_path / "dirty2.jpg"
    p3 = tmp_path / "clean3.jpg"
    _make_card_image(p1)
    _make_card_image(p2)
    _make_card_image(p3)

    fp3 = VisualFingerprint(
        card_id="clean3.jpg",
        image_path=str(p3),
        sha256_hash="3" * 64,
        role=CardRole.STANDALONE,
        full_transcript="Clean Toast\n1 slice bread\n1. Toast.",
        ocr_confidence=0.82,  # tests tuned >= 0.80 reuse threshold
    )

    def _batch_handler(req: LLMRequest, _idx: int) -> Any:
        if req.stage == LLMStage.TRANSCRIBE:
            return FaceTranscriptList(
                faces=[FaceTranscript(face_index=0, text="Muffins\n1 cup flour\n1. Bake.", confidence=0.70)]
            )
        if req.stage == LLMStage.STRUCTURE:
            if (req.metadata or {}).get("secondary_read"):
                return _recipe_resp("Muffins")
            # Emit a title triggering INFERRED_TITLE so balanced self-consistency runs for item 1
            if "dirty1" in str(req.parts[0]) or not any(isinstance(p, ImagePart) for p in req.parts):
                return _recipe_resp("Clean Toast")
            return _recipe_resp("Muffins")
        raise AssertionError(f"Unexpected stage {req.stage}")

    client = _RoutingStubClient(use_batch_api=True, handler=lambda r: _batch_handler(r, 0), batch_handler=_batch_handler)
    settings = Settings(quality_profile="balanced")
    pipeline = ExtractionPipeline(
        llm_client=client,
        settings=settings,
        grounding=AsyncMock(side_effect=lambda r, t, c, s, **kw: (r, [])),
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )

    # Mark recipe 0 low confidence via an illegible marker in transcribe for consistency trigger
    def _batch_handler2(req: LLMRequest, idx: int) -> Any:
        if req.stage == LLMStage.TRANSCRIBE:
            if idx == 0:
                return FaceTranscriptList(
                    faces=[FaceTranscript(face_index=0, text="Muffins [illegible: fade]\n1 cup flour", confidence=0.65)]
                )
            return FaceTranscriptList(
                faces=[FaceTranscript(face_index=0, text="Scones\n2 cups flour", confidence=0.95)]
            )
        if req.stage == LLMStage.STRUCTURE:
            if (req.metadata or {}).get("secondary_read"):
                return _recipe_resp("Muffins")
            text_blob = "\n".join(p.text for p in req.parts if isinstance(p, TextPart))
            if "[illegible: fade]" in text_blob:
                return RecipeStructureResponse(
                    title="Muffins",
                    sections=[
                        {
                            "name": None,
                            "ingredients": [
                                {
                                    "original_text": "1 cup [illegible: fade] flour",
                                    "quantity": "1",
                                    "unit": "cup",
                                    "item": "flour",
                                    "legibility": "UNCERTAIN",
                                    "source_face": 0,
                                }
                            ],
                            "steps": [{"original_text": "1. Bake.", "text": "Bake.", "source_face": 0}],
                        }
                    ],
                )
            return _recipe_resp("Batch Recipe")
        raise AssertionError(f"Unexpected stage {req.stage}")

    client._batch_handler = _batch_handler2
    results = await pipeline.run_batch(
        [
            ExtractionBatchItem(face_paths=[p1], card_ids=["dirty1.jpg"]),
            ExtractionBatchItem(face_paths=[p2], card_ids=["dirty2.jpg"]),
            ExtractionBatchItem(face_paths=[p3], precomputed_fingerprints={"clean3.jpg": fp3}, card_ids=["clean3.jpg"]),
        ]
    )

    assert len(results) == 3
    assert all(not isinstance(r, Exception) for r in results)
    assert "transcribe" in results[0].passes
    assert "transcribe" in results[1].passes
    assert "transcribe_reused" in results[2].passes
    assert "consistency" in results[0].passes  # item 0 had [illegible] -> ILLEGIBLE_CONTENT -> flagged consistency

    # Verify batching: 1 batch for TRANSCRIBE (2 items), 1 batch for STRUCTURE (3 items), 1 batch for CONSISTENCY
    assert [len(b) for b in client.generate_batch_calls] == [2, 3, 1]
    assert client.generate_batch_calls[0][0].stage == LLMStage.TRANSCRIBE
    assert client.generate_batch_calls[1][0].stage == LLMStage.STRUCTURE
    assert client.generate_batch_calls[2][0].stage == LLMStage.STRUCTURE
    assert client.generate_batch_calls[2][0].metadata.get("secondary_read") is True


@pytest.mark.asyncio
async def test_stage5_batch_partial_error_retries_only_failed_item(tmp_path: Path) -> None:
    p1 = tmp_path / "ok.jpg"
    p2 = tmp_path / "bad_json.jpg"
    _make_card_image(p1)
    _make_card_image(p2)

    fp1 = VisualFingerprint(
        card_id="ok.jpg",
        image_path=str(p1),
        sha256_hash="1" * 64,
        role=CardRole.STANDALONE,
        full_transcript="Good Soup\n1 cup water",
        ocr_confidence=0.95,
    )
    fp2 = VisualFingerprint(
        card_id="bad_json.jpg",
        image_path=str(p2),
        sha256_hash="2" * 64,
        role=CardRole.STANDALONE,
        full_transcript="Recovered Stew\n2 cups stock",
        ocr_confidence=0.95,
    )

    def _batch_handler(req: LLMRequest, idx: int) -> Any:
        if req.stage == LLMStage.STRUCTURE and idx == 1:
            return ExtractionUnavailable(
                "Malformed JSON in batch",
                reason=FailureReason.INVALID_RESPONSE,
                details={"raw_text": ""},
            )
        return _recipe_resp("Good Soup")

    def _realtime_handler(req: LLMRequest) -> Any:
        return _recipe_resp("Recovered Stew")

    client = _RoutingStubClient(use_batch_api=True, handler=_realtime_handler, batch_handler=_batch_handler)
    pipeline = ExtractionPipeline(
        llm_client=client,
        settings=Settings(quality_profile="economy"),
        grounding=None,
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )

    results = await pipeline.run_batch(
        [
            ExtractionBatchItem(face_paths=[p1], precomputed_fingerprints={"ok.jpg": fp1}, card_ids=["ok.jpg"]),
            ExtractionBatchItem(face_paths=[p2], precomputed_fingerprints={"bad_json.jpg": fp2}, card_ids=["bad_json.jpg"]),
        ]
    )

    assert len(results) == 2
    assert results[0].recipe.title == "Good Soup"
    assert results[1].recipe.title == "Recovered Stew"
    # Only the 1 failed item triggered a realtime STRUCTURE retry
    assert len(client.generate_calls) == 1
    assert client.generate_calls[0].stage == LLMStage.STRUCTURE


@pytest.mark.asyncio
async def test_gemini_batch_runner_allow_partial_errors_preserves_usage_and_sibling_results() -> None:
    prices = PriceTable(
        prices={
            "gemini-4-hydrogen": ModelPrice(
                model="gemini-4-hydrogen", input_per_mtok=1.5, output_per_mtok=7.5, batch_discount=0.5
            )
        }
    )
    ledger = CostLedger(prices=prices)
    fake_job = type(
        "FakeJob",
        (),
        {
            "name": "batches/test_partial",
            "state": "JOB_STATE_SUCCEEDED",
            "dest": type(
                "Dest",
                (),
                {
                    "inlined_responses": [
                        {
                            "key": "req_00000",
                            "response": {
                                "text": '{"title": "Valid", "sections": []}',
                                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20},
                            },
                        },
                        {
                            "key": "req_00001",
                            "response": {
                                "text": "",
                                "usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 0},
                            },
                        },
                    ]
                },
            )(),
        },
    )()

    class _FakeBatches:
        async def create(self, **_kw: Any) -> Any:
            return fake_job

    fake_sdk = type("FakeSDK", (), {"aio": type("Aio", (), {"batches": _FakeBatches()})()})()
    runner = GeminiBatchRunner(fake_sdk, ledger=ledger, poll_initial_delay_s=0.0)
    reqs = [
        LLMRequest(stage=LLMStage.STRUCTURE, model="gemini-4-hydrogen", parts=[TextPart(text="a")], response_model=RecipeStructureResponse),
        LLMRequest(stage=LLMStage.STRUCTURE, model="gemini-4-hydrogen", parts=[TextPart(text="b")], response_model=RecipeStructureResponse),
    ]
    res = await runner.run_batch(reqs, allow_partial_errors=True)
    assert len(res) == 2
    assert isinstance(res[0], LLMResponse)
    assert isinstance(res[1], ExtractionUnavailable)
    # Both items recorded usage even though item 1 had empty text
    assert ledger.calls == 2
    assert all(r.is_batch is True for r in ledger.get_records())


# ---------------------------------------------------------------------------
# 5. Calibrated Thinking Budgets & Placeholder Normalization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_stages_populate_calibrated_thinking_budgets(tmp_path: Path) -> None:
    settings = Settings(quality_profile="balanced")
    recorded: List[LLMRequest] = []

    def _capture(req: LLMRequest) -> Any:
        recorded.append(req)
        if req.stage == LLMStage.FINGERPRINT:
            return FingerprintV2Response(visible_title="Cake", role=CardRole.STANDALONE)
        if req.stage == LLMStage.SET_VERIFY:
            return SetVerificationResponse(continuations=[], rejected=[], confidence=0.9)
        if req.stage == LLMStage.TRANSCRIBE:
            return FaceTranscriptList(faces=[FaceTranscript(face_index=0, text="Cake\n1 cup sugar", confidence=0.9)])
        if req.stage == LLMStage.STRUCTURE:
            return _recipe_resp("Cake")
        if req.stage == LLMStage.GROUNDING:
            return GroundingBatchResponse(checks=[])
        if req.stage == LLMStage.REPAIR:
            return _recipe_resp("Cake")
        raise AssertionError(req.stage)

    client = _RoutingStubClient(use_batch_api=False, handler=_capture)
    img_path = tmp_path / "cake.jpg"
    _make_card_image(img_path)

    vis = GeminiVisualExtractor(llm_client=client)
    vis.settings = settings
    fp = await vis.extract(img_path)

    sv = SetVerifier(llm_client=client, settings=settings)
    await sv.verify(fp, [fp.model_copy(update={"card_id": "c2", "sha256_hash": "b" * 64})])

    face = PreparedFace(
        face_index=0, n_faces=1, data=img_path.read_bytes(), mime_type="image/jpeg", variant="standard", long_edge_px=120, label="Face 1 of 1"
    )
    tr = await transcribe([face], client, settings)
    rec = await structure(tr, [face], client, settings)
    rec.warnings.append(
        # trigger grounding LLM via ungrounded line and flagged consistency
        # by adding an ingredient not present in transcript
        type(rec.sections[0].ingredients[0].model_copy()) if False else None  # noqa
    ) if False else None
    rec.sections[0].ingredients.append(
        IngredientLine(original_text="missing spice", item="spice", source_face=0)
    )
    await ground(rec, tr, client, settings)
    await validate_and_repair("{bad json", client, settings)
    await self_consistency(rec, tr, [face], client, settings)

    by_stage = {r.stage: r for r in recorded if not (r.metadata or {}).get("secondary_read")}
    cons_req = next(r for r in recorded if (r.metadata or {}).get("secondary_read"))

    assert by_stage[LLMStage.FINGERPRINT].thinking_budget == 256
    assert by_stage[LLMStage.SET_VERIFY].thinking_budget == 512
    assert by_stage[LLMStage.TRANSCRIBE].thinking_budget == 512
    assert by_stage[LLMStage.STRUCTURE].thinking_budget == 0
    assert by_stage[LLMStage.STRUCTURE].max_output_tokens >= 8192
    assert by_stage[LLMStage.GROUNDING].thinking_budget == 0
    assert by_stage[LLMStage.REPAIR].thinking_budget == 256
    assert by_stage[LLMStage.REPAIR].max_output_tokens >= 8192
    assert cons_req.thinking_budget == 0


@pytest.mark.asyncio
async def test_illegible_spans_placeholder_normalized_for_reuse(tmp_path: Path) -> None:
    img = tmp_path / "clean.jpg"
    _make_card_image(img)

    resp = FingerprintV2Response(
        visible_title="Plain Bread",
        role=CardRole.STANDALONE,
        full_transcript="Plain Bread\n3 cups flour\n1. Bake.",
        illegible_spans=["none", "N/A", "  "],
        ocr_confidence=0.81,
    )
    fp = await GeminiVisualExtractor(llm_client=ScriptedLLMClient([resp])).extract(img)
    assert fp.illegible_spans == []

    client = ScriptedLLMClient([_recipe_resp("Plain Bread")])
    pipeline = ExtractionPipeline(
        llm_client=client,
        settings=Settings(quality_profile="balanced"),
        grounding=AsyncMock(side_effect=lambda r, t, c, s, **kw: (r, [])),
        repairer=AsyncMock(side_effect=lambda r, c, s: Recipe.model_validate(r)),
        normalizer=lambda r: r,
    )
    res = await pipeline.run([img], precomputed_fingerprints={fp.card_id: fp})
    assert "transcribe_reused" in res.passes
    assert len(client.requests) == 1
    assert client.requests[0].stage == LLMStage.STRUCTURE
