"""Offline tests for Pre-Eval Harness & Batch/Signals Wiring (Wave 4.5)."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport
from PIL import Image

from evals.harness.run import (
    compute_deck_timeout,
    create_run_parser,
    main as harness_main,
    run_eval,
)
from recipeboxer.agent.orchestrator import RecipeBoxerAgent
from recipeboxer.agent.session import PipelineSession, SessionManager
from recipeboxer.ai.client import (
    LLMClient,
    LLMRequest,
    LLMResponse,
    LLMStage,
    ScriptedLLMClient,
    UsageTokens,
)
from recipeboxer.api.app import create_app
from recipeboxer.config import DEFAULT_STAGE_TIMEOUTS, Settings
from recipeboxer.correlation.engine import FeatureToggles, GroupingEngine, GroupingResult
from recipeboxer.correlation.semantic import SetVerificationResponse, SetVerifier
from recipeboxer.ingestion.scanner import ScannedCard
from recipeboxer.models.domain import CardRole, VisualFingerprint
from recipeboxer.models.pipeline import PipelineStartRequest, ScanOrderMode
from recipeboxer.models.recipe import Recipe, RecipeSection, IngredientLine, Step
from recipeboxer.storage.cache import FingerprintCache
from recipeboxer.storage.session_store import SessionStore
from recipeboxer.vision.fingerprint import (
    FingerprintExtractor,
    FingerprintV2Response,
    GeminiVisualExtractor,
)


def _make_image_bytes(color: tuple[int, int, int] = (240, 235, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _make_scanned_card(tmp_path: Path, name: str, color: tuple[int, int, int]) -> ScannedCard:
    p = tmp_path / name
    raw = _make_image_bytes(color)
    p.write_bytes(raw)
    return ScannedCard(
        card_id=name,
        file_path=p,
        filename=name,
        sha256_hash=hashlib.sha256(raw).hexdigest(),
        file_size_bytes=len(raw),
        width=80,
        height=60,
        format="JPEG",
        mode="RGB",
    )


def _make_fp(
    card_id: str,
    *,
    role: CardRole = CardRole.SEQUENCE_START,
    title: Optional[str] = None,
    full_transcript: Optional[str] = None,
    looks_like_back: bool = False,
) -> VisualFingerprint:
    return VisualFingerprint(
        card_id=card_id,
        image_path=f"/fake/{card_id}",
        sha256_hash=hashlib.sha256(card_id.encode("utf-8")).hexdigest(),
        role=role,
        visible_title=title,
        full_transcript=full_transcript,
        looks_like_back=looks_like_back,
        ocr_confidence=0.95 if full_transcript else None,
    )


class _BatchStubClient(LLMClient):
    """Offline LLMClient stub recording generate() vs generate_batch() calls."""

    def __init__(
        self,
        *,
        use_batch_api: bool = True,
        batch_responses: Optional[List[Any]] = None,
        realtime_responses: Optional[List[Any]] = None,
    ) -> None:
        self.use_batch_api = use_batch_api
        self._batch_queues = list(batch_responses or [])
        self._rt_iter = iter(realtime_responses or [])
        self.generate_calls: List[LLMRequest] = []
        self.generate_batch_calls: List[List[LLMRequest]] = []

    async def generate(self, request: LLMRequest) -> LLMResponse[Any]:
        self.generate_calls.append(request)
        payload = next(self._rt_iter)
        return LLMResponse(
            parsed=payload,
            raw_text="",
            usage=UsageTokens(input_tokens=10, output_tokens=5, total_tokens=15),
            model=request.model,
            latency_ms=1.0,
        )

    async def generate_batch(
        self,
        requests: Sequence[LLMRequest],
        *,
        max_concurrency: Optional[int] = None,
    ) -> List[LLMResponse[Any]]:
        reqs = list(requests)
        self.generate_batch_calls.append(reqs)
        if not self.use_batch_api:
            return await super().generate_batch(reqs, max_concurrency=max_concurrency)
        out: List[LLMResponse[Any]] = []
        for req in reqs:
            payload = self._batch_queues.pop(0)
            out.append(
                LLMResponse(
                    parsed=payload,
                    raw_text="",
                    usage=UsageTokens(input_tokens=10, output_tokens=5, total_tokens=15),
                    model=req.model,
                    latency_ms=1.0,
                )
            )
        return out


class _EmptyImages:
    def get(self, card_id: str) -> Optional[bytes]:
        return None


# ===========================================================================
# 1. Config FINGERPRINT timeout
# ===========================================================================


def test_fingerprint_stage_timeout_raised_to_60s() -> None:
    assert DEFAULT_STAGE_TIMEOUTS["FINGERPRINT"] == 60.0
    settings = Settings()
    assert settings.get_stage_timeout("FINGERPRINT") == 60.0
    assert settings.get_stage_timeout(LLMStage.FINGERPRINT) == 60.0


# ===========================================================================
# 2. Stage 2 FingerprintExtractor.extract_batch & Orchestrator Wiring
# ===========================================================================


@pytest.mark.asyncio
async def test_fingerprint_extract_batch_uses_generate_batch_and_caches(tmp_path: Path) -> None:
    c1 = _make_scanned_card(tmp_path, "c1.jpg", (250, 240, 230))
    c2 = _make_scanned_card(tmp_path, "c2.jpg", (230, 240, 250))
    c3 = _make_scanned_card(tmp_path, "c3.jpg", (240, 250, 230))

    cache = FingerprintCache(":memory:")
    # Pre-seed c2 in cache so only c1 and c3 should be batched
    seed_client = ScriptedLLMClient([
        FingerprintV2Response(visible_title="Cached Soup", role=CardRole.STANDALONE)
    ])
    seed_ext = FingerprintExtractor(llm_client=seed_client, cache=cache)
    await seed_ext.extract(c2)
    assert len(seed_client.requests) == 1

    batch_client = _BatchStubClient(
        use_batch_api=True,
        batch_responses=[
            FingerprintV2Response(visible_title="Batch Salad", role=CardRole.STANDALONE),
            FingerprintV2Response(visible_title="Batch Cake", role=CardRole.SEQUENCE_START),
        ],
    )
    extractor = FingerprintExtractor(llm_client=batch_client, cache=cache)

    fps = await extractor.extract_batch([c1, c2, c3])

    assert [fp.card_id for fp in fps] == ["c1.jpg", "c2.jpg", "c3.jpg"]
    assert [fp.visible_title for fp in fps] == ["Batch Salad", "Cached Soup", "Batch Cake"]
    assert len(batch_client.generate_calls) == 0
    assert len(batch_client.generate_batch_calls) == 1
    assert len(batch_client.generate_batch_calls[0]) == 2
    assert all(r.stage == LLMStage.FINGERPRINT for r in batch_client.generate_batch_calls[0])

    # Second run hits FingerprintCache for all 3 cards with zero new batch calls
    fps_cached = await extractor.extract_batch([c1, c2, c3])
    assert [fp.visible_title for fp in fps_cached] == ["Batch Salad", "Cached Soup", "Batch Cake"]
    assert len(batch_client.generate_batch_calls) == 1


@pytest.mark.asyncio
async def test_fingerprint_extract_batch_realtime_fallback_when_batch_disabled(tmp_path: Path) -> None:
    c1 = _make_scanned_card(tmp_path, "r1.jpg", (210, 220, 230))
    c2 = _make_scanned_card(tmp_path, "r2.jpg", (230, 210, 220))

    rt_client = _BatchStubClient(
        use_batch_api=False,
        realtime_responses=[
            FingerprintV2Response(visible_title="RT One", role=CardRole.STANDALONE),
            FingerprintV2Response(visible_title="RT Two", role=CardRole.STANDALONE),
        ],
    )
    extractor = GeminiVisualExtractor(llm_client=rt_client)
    fps = await extractor.extract_batch([c1, c2])

    assert [fp.visible_title for fp in fps] == ["RT One", "RT Two"]
    assert len(rt_client.generate_batch_calls) == 0
    assert len(rt_client.generate_calls) == 2


@pytest.mark.asyncio
async def test_orchestrator_stage2_calls_extract_batch_when_use_batch_api_true(tmp_path: Path) -> None:
    scans_dir = tmp_path / "scans"
    scans_dir.mkdir()
    _make_scanned_card(scans_dir, "a.jpg", (245, 245, 245))
    _make_scanned_card(scans_dir, "b.jpg", (235, 235, 235))

    batch_client = _BatchStubClient(
        use_batch_api=True,
        batch_responses=[
            FingerprintV2Response(visible_title="Recipe A", role=CardRole.STANDALONE),
            FingerprintV2Response(visible_title="Recipe B", role=CardRole.STANDALONE),
        ],
    )
    vis_ext = GeminiVisualExtractor(llm_client=batch_client)

    async def _stub_recipe_extract(*args: Any, **kwargs: Any) -> Recipe:
        return Recipe(
            title="Stub",
            sections=[RecipeSection(ingredients=[IngredientLine(original_text="1 cup flour")], steps=[Step(original_text="Bake.")])],
        )

    session = PipelineSession(
        config=PipelineStartRequest(scans_dir=str(scans_dir), auto_approve=True, use_batch_api=True),
        settings=Settings(export_dir=tmp_path / "exports", cache_dir=tmp_path / "cache"),
        cache=FingerprintCache(":memory:"),
        extractor=vis_ext,
        recipe_extractor_fn=_stub_recipe_extract,
    )

    agent = RecipeBoxerAgent(
        settings=session.settings,
        cache=session.cache,
        visual_extractor=vis_ext,
        grouping_engine=GroupingEngine(),
    )

    with patch.object(vis_ext, "extract_batch", wraps=vis_ext.extract_batch) as spy_extract_batch:
        await agent.run_pipeline(session)

    spy_extract_batch.assert_awaited_once()
    assert len(batch_client.generate_batch_calls) >= 1
    assert any(
        all(req.stage == LLMStage.FINGERPRINT for req in call) and len(call) == 2
        for call in batch_client.generate_batch_calls
    )
    assert len(batch_client.generate_calls) == 0


# ===========================================================================
# 3. Stage 3 SetVerifier.verify_batch & GroupingEngine Batch Execution
# ===========================================================================


@pytest.mark.asyncio
async def test_set_verifier_verify_batch_submits_together_and_escalates_ambiguous() -> None:
    a1 = _make_fp("a1", title="Pie", full_transcript="Apple Pie\nSlice apples")
    c1 = _make_fp("c1", full_transcript="Bake at 350F for 40 min.")
    a2 = _make_fp("a2", title="Soup", full_transcript="Tomato Soup\nSimmer tomatoes")
    c2 = _make_fp("c2", full_transcript="Serve hot with bread.")

    batch_client = _BatchStubClient(
        use_batch_api=True,
        batch_responses=[
            # Pass 1: a1 confident (no escalation), a2 ambiguous (0.50 -> escalates)
            SetVerificationResponse(
                continuations=["Candidate 1"],
                rejected=[],
                evidence_quotes=["Bake at 350F"],
                confidence=0.92,
            ),
            SetVerificationResponse(
                continuations=[],
                rejected=["Candidate 1"],
                evidence_quotes=["Simmer tomatoes"],
                confidence=0.50,
            ),
            # Escalation batch for a2 only
            SetVerificationResponse(
                continuations=["Candidate 1"],
                rejected=[],
                evidence_quotes=["Serve hot with bread."],
                confidence=0.88,
            ),
        ],
    )
    verifier = SetVerifier(llm_client=batch_client, settings=Settings())

    results = await verifier.verify_batch(
        [(a1, [c1]), (a2, [c2])],
        images=_EmptyImages(),
    )

    assert len(results) == 2
    assert results[0].continuations == ["c1"]
    assert results[1].continuations == ["c2"]
    assert len(batch_client.generate_calls) == 0
    # 1 batch call for both pass-1 jobs + 1 batch call for the 1 escalated job
    assert len(batch_client.generate_batch_calls) == 2
    assert len(batch_client.generate_batch_calls[0]) == 2
    assert len(batch_client.generate_batch_calls[1]) == 1

    # Cache hit on re-run makes 0 additional calls
    cached_results = await verifier.verify_batch([(a1, [c1]), (a2, [c2])], images=_EmptyImages())
    assert len(cached_results) == 2
    assert len(batch_client.generate_batch_calls) == 2


@pytest.mark.asyncio
async def test_grouping_engine_batches_pass1_when_use_batch_api_true() -> None:
    a1 = _make_fp("a1", role=CardRole.SEQUENCE_START, title="Bread", full_transcript="White Bread\nMix flour and yeast")
    c1 = _make_fp("c1", role=CardRole.SEQUENCE_CONTINUATION, full_transcript="Knead 10 minutes and bake.", looks_like_back=True)
    a2 = _make_fp("a2", role=CardRole.SEQUENCE_START, title="Stew", full_transcript="Beef Stew\nBrown beef cubes")
    c2 = _make_fp("c2", role=CardRole.SEQUENCE_CONTINUATION, full_transcript="Simmer 2 hours until tender.", looks_like_back=True)

    batch_client = _BatchStubClient(
        use_batch_api=True,
        batch_responses=[
            SetVerificationResponse(continuations=["Candidate 1"], rejected=[], evidence_quotes=["Knead 10 minutes"], confidence=0.9),
            SetVerificationResponse(continuations=["Candidate 1"], rejected=[], evidence_quotes=["Simmer 2 hours"], confidence=0.9),
        ],
    )
    engine = GroupingEngine()
    res = await engine.group(
        [a1, c1, a2, c2],
        _EmptyImages(),
        llm_client=batch_client,
        toggles=FeatureToggles(set_verify=True),
    )

    assert len(res.verifications) == 2
    assert len(batch_client.generate_calls) == 0
    assert len(batch_client.generate_batch_calls) == 1
    assert len(batch_client.generate_batch_calls[0]) == 2


@pytest.mark.asyncio
async def test_grouping_engine_preserves_realtime_when_use_batch_api_false() -> None:
    a1 = _make_fp("a1", role=CardRole.SEQUENCE_START, title="Bread", full_transcript="White Bread\nMix flour")
    c1 = _make_fp("c1", role=CardRole.SEQUENCE_CONTINUATION, full_transcript="Bake 30 min.", looks_like_back=True)
    a2 = _make_fp("a2", role=CardRole.SEQUENCE_START, title="Soup", full_transcript="Soup\nBoil water")
    c2 = _make_fp("c2", role=CardRole.SEQUENCE_CONTINUATION, full_transcript="Serve warm.", looks_like_back=True)

    rt_client = _BatchStubClient(
        use_batch_api=False,
        realtime_responses=[
            SetVerificationResponse(continuations=["Candidate 1"], rejected=[], evidence_quotes=["Bake 30 min."], confidence=0.9),
            SetVerificationResponse(continuations=["Candidate 1"], rejected=[], evidence_quotes=["Serve warm."], confidence=0.9),
        ],
    )
    engine = GroupingEngine()
    res = await engine.group(
        [a1, c1, a2, c2],
        _EmptyImages(),
        llm_client=rt_client,
        toggles=FeatureToggles(set_verify=True),
    )

    assert len(res.verifications) == 2
    assert len(rt_client.generate_batch_calls) == 0
    assert len(rt_client.generate_calls) == 2


# ===========================================================================
# 4. Forward scan_order_mode & use_batch_api in orchestrator & /cards/upload
# ===========================================================================


@pytest.mark.asyncio
async def test_orchestrator_forwards_scan_order_mode_and_use_batch_api(tmp_path: Path) -> None:
    scans_dir = tmp_path / "scans"
    scans_dir.mkdir()
    _make_scanned_card(scans_dir, "c1.jpg", (245, 245, 245))

    captured_group_kwargs: List[Dict[str, Any]] = []
    created_client_kwargs: List[Dict[str, Any]] = []

    class _SpyGroupingEngine(GroupingEngine):
        async def group(self, fps, images, **kwargs):
            captured_group_kwargs.append(dict(kwargs))
            return GroupingResult(chains=[[fp.card_id for fp in fps]], proposals=[], evidence=[], verifications=[])

    def _fake_create_llm_client(settings=None, **kwargs):
        created_client_kwargs.append(dict(kwargs))
        return _BatchStubClient(use_batch_api=bool(kwargs.get("use_batch_api", False)))

    # Case A: scan_order_mode="sequential", use_batch_api=True
    session = PipelineSession(
        config=PipelineStartRequest(
            scans_dir=str(scans_dir),
            auto_approve=True,
            scan_order_mode=ScanOrderMode.SEQUENTIAL,
            use_batch_api=True,
        ),
        settings=Settings(gemini_api_key="live-test-key", export_dir=tmp_path / "exp", cache_dir=tmp_path / "cache"),
        cache=FingerprintCache(":memory:"),
        extractor=lambda card: _make_fp(card.card_id, role=CardRole.STANDALONE, title="Card"),
        grouping_engine=_SpyGroupingEngine(),
    )
    agent = RecipeBoxerAgent(settings=session.settings, cache=session.cache)

    with patch("recipeboxer.ai.client.create_llm_client", side_effect=_fake_create_llm_client):
        await agent.run_pipeline(session)

    assert len(captured_group_kwargs) == 1
    assert captured_group_kwargs[0]["scan_order_mode"] == ScanOrderMode.SEQUENTIAL
    assert created_client_kwargs[0]["use_batch_api"] is True

    # Case B: dict config without scan_order_mode defaults to "unordered" and use_batch_api=False
    captured_group_kwargs.clear()
    created_client_kwargs.clear()
    session_default = PipelineSession(
        config={"scans_dir": str(scans_dir), "auto_approve": True},
        settings=Settings(gemini_api_key="live-test-key", export_dir=tmp_path / "exp2", cache_dir=tmp_path / "cache2"),
        cache=FingerprintCache(":memory:"),
        extractor=lambda card: _make_fp(card.card_id, role=CardRole.STANDALONE, title="Card"),
        grouping_engine=_SpyGroupingEngine(),
    )
    with patch("recipeboxer.ai.client.create_llm_client", side_effect=_fake_create_llm_client):
        await agent.run_pipeline(session_default)

    assert len(captured_group_kwargs) == 1
    assert captured_group_kwargs[0]["scan_order_mode"] == "unordered"
    assert created_client_kwargs[0]["use_batch_api"] is False


@pytest.mark.asyncio
async def test_cards_upload_forwards_use_batch_api_and_scan_order_mode(tmp_path: Path) -> None:
    mgr = SessionManager()
    store = SessionStore(db_path=tmp_path / "sessions.db")
    settings = Settings(cache_dir=tmp_path / "cache", export_dir=tmp_path / "exports")
    app = create_app(session_manager=mgr, session_store=store, settings=settings)

    img_bytes = _make_image_bytes((220, 220, 220))
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Explicit use_batch_api=true & scan_order_mode=sequential
        res = await client.post(
            "/api/cards/upload",
            files=[("files", ("card1.jpg", img_bytes, "image/jpeg"))],
            data={
                "session_id": "sess_batch_sig",
                "use_batch_api": "true",
                "scan_order_mode": "sequential",
            },
        )
        assert res.status_code == 200
        sess = mgr.get_session("sess_batch_sig")
        assert sess is not None
        assert isinstance(sess.config, PipelineStartRequest)
        assert sess.config.use_batch_api is True
        assert sess.config.scan_order_mode == ScanOrderMode.SEQUENTIAL

        # 2. Defaults when omitted
        res_def = await client.post(
            "/api/cards/upload",
            files=[("files", ("card2.jpg", img_bytes, "image/jpeg"))],
            data={"session_id": "sess_defaults"},
        )
        assert res_def.status_code == 200
        sess_def = mgr.get_session("sess_defaults")
        assert sess_def is not None
        assert sess_def.config.use_batch_api is False
        assert sess_def.config.scan_order_mode == ScanOrderMode.UNORDERED

        # 3. Invalid scan_order_mode returns 400
        res_bad = await client.post(
            "/api/cards/upload",
            files=[("files", ("card3.jpg", img_bytes, "image/jpeg"))],
            data={"scan_order_mode": "bogus_order"},
        )
        assert res_bad.status_code == 400


# ===========================================================================
# 5. evals/harness/run.py --batch Flag & Timeout Ceiling
# ===========================================================================


def test_harness_cli_parses_batch_flag_and_forwards_to_runner(tmp_path: Path) -> None:
    parser = create_run_parser()
    assert parser.parse_args([]).batch is False
    assert parser.parse_args(["--batch"]).batch is True

    with patch("evals.harness.run.run_benchmark", return_value={"status": "ok"}) as mock_bench:
        rc = harness_main(["--tier", "T0", "--out", str(tmp_path), "--batch"])
    assert rc == 0
    mock_bench.assert_called_once()
    assert mock_bench.call_args.kwargs["use_batch_api"] is True


def test_harness_run_eval_appends_batch_flag_and_raises_timeout_ceiling(tmp_path: Path) -> None:
    assert compute_deck_timeout(2, None, use_batch_api=False) == 300
    assert compute_deck_timeout(2, None, use_batch_api=True) == 3600
    assert compute_deck_timeout(2, 500, use_batch_api=True) == 3600
    assert compute_deck_timeout(2, 7200, use_batch_api=True) == 7200

    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    _make_scanned_card(img_dir, "c1.jpg", (240, 240, 240))

    recorded_cmds: List[List[str]] = []
    recorded_timeouts: List[int] = []

    def _fake_subprocess_run(cmd, **kwargs):
        if cmd[:2] == ["git", "rev-parse"]:
            return SimpleNamespace(returncode=0, stdout="deadbeef\n", stderr="")
        recorded_cmds.append(list(cmd))
        recorded_timeouts.append(kwargs["timeout"])
        out_idx = cmd.index("--out") + 1
        Path(cmd[out_idx]).write_text(
            json.dumps({"status": "ok", "recipes": [], "unassigned_image_ids": [], "failures": [], "ledger": {"calls": []}}),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with patch("evals.harness.run.subprocess.run", side_effect=_fake_subprocess_run):
        run_eval(
            tier="T0",
            out_dir=tmp_path / "out_batch",
            images_dir=img_dir,
            timeout_s=120,
            use_batch_api=True,
        )
        run_eval(
            tier="T0",
            out_dir=tmp_path / "out_rt",
            images_dir=img_dir,
            timeout_s=120,
            use_batch_api=False,
        )

    assert "--batch" in recorded_cmds[0]
    assert recorded_timeouts[0] >= 3600

    assert "--batch" not in recorded_cmds[1]
    assert recorded_timeouts[1] == 120
