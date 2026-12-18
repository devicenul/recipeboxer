"""Offline tests for Phase 1 Wave 3: Gemini Batch API & 0.5x Batch Pricing."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import BaseModel

from recipeboxer.ai.batch import DEFAULT_INLINE_LIMIT_BYTES, GeminiBatchRunner
from recipeboxer.ai.client import (
    GenAIClient,
    ImagePart,
    InMemoryUsageLedger,
    LLMRequest,
    LLMResponse,
    LLMStage,
    ScriptedLLMClient,
    TextPart,
    UsageRecord,
    UsageTokens,
)
from recipeboxer.ai.cost import (
    BudgetExceeded,
    BudgetGuard,
    BudgetUnpriced,
    CostLedger,
    ModelPrice,
    PriceTable,
    estimate_batch_cost,
)
from recipeboxer.cli import create_analyze_parser, main as cli_main
from recipeboxer.config import Settings
from recipeboxer.models.failures import StageUnavailableError
from recipeboxer.models.pipeline import PipelineStartRequest
from recipeboxer.models.session import IngestionConfig
from recipeboxer.storage.session_store import SessionStore
from recipeboxer.storage.settings_store import SettingsStore, UserSettings


class SampleRecipeOut(BaseModel):
    title: str
    servings: int = 4


def _make_mock_response(
    text: str,
    *,
    prompt_tokens: int = 100,
    candidates_tokens: int = 40,
    thinking_tokens: int = 0,
) -> MagicMock:
    resp = MagicMock()
    resp.text = text
    resp.parsed = None
    cand = MagicMock()
    cand.finish_reason = "STOP"
    part = MagicMock()
    part.text = text
    part.thought = False
    cand.content.parts = [part]
    resp.candidates = [cand]
    usage = MagicMock()
    usage.prompt_token_count = prompt_tokens
    usage.candidates_token_count = candidates_tokens
    usage.thoughts_token_count = thinking_tokens
    usage.total_token_count = prompt_tokens + candidates_tokens + thinking_tokens
    resp.usage_metadata = usage
    return resp


# ===========================================================================
# 1. Default LLMClient.generate_batch Fallback & GenAIClient Routing
# ===========================================================================


@pytest.mark.asyncio
async def test_scripted_client_inherits_generate_batch_fallback() -> None:
    client = ScriptedLLMClient([
        {"title": "Apple Crisp", "servings": 6},
        {"title": "Lemon Bars", "servings": 12},
    ])
    reqs = [
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            parts=[TextPart(text="card 1")],
            response_model=SampleRecipeOut,
        ),
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            parts=[TextPart(text="card 2")],
            response_model=SampleRecipeOut,
        ),
    ]
    assert await client.generate_batch([]) == []

    resps = await client.generate_batch(reqs)
    assert len(resps) == 2
    assert isinstance(resps[0].parsed, SampleRecipeOut)
    assert resps[0].parsed.title == "Apple Crisp"
    assert resps[1].parsed.title == "Lemon Bars"
    assert client.call_count == 2


@pytest.mark.asyncio
async def test_genai_client_generate_batch_realtime_fallback_when_batch_disabled() -> None:
    fake_sdk = MagicMock()
    fake_sdk.aio.models.generate_content = AsyncMock(
        side_effect=[
            _make_mock_response('{"title": "First", "servings": 2}'),
            _make_mock_response('{"title": "Second", "servings": 4}'),
        ]
    )
    fake_sdk.aio.batches.create = AsyncMock()
    ledger = InMemoryUsageLedger()
    client = GenAIClient(
        api_key="test-key",
        genai_client=fake_sdk,
        ledger=ledger,
        use_batch_api=False,
    )
    reqs = [
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            parts=[TextPart(text="one")],
            response_model=SampleRecipeOut,
        ),
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            parts=[TextPart(text="two")],
            response_model=SampleRecipeOut,
        ),
    ]

    resps = await client.generate_batch(reqs)
    assert [r.parsed.title for r in resps] == ["First", "Second"]
    assert fake_sdk.aio.models.generate_content.call_count == 2
    fake_sdk.aio.batches.create.assert_not_called()
    assert all(rec.is_batch is False for rec in ledger.get_records())


# ===========================================================================
# 2. 0.5x Batch Pricing & CostLedger
# ===========================================================================


def test_usage_record_is_batch_default_and_cost_discount(tmp_path: Path) -> None:
    rec_default = UsageRecord(
        stage="STRUCTURE",
        model="gemini-4-hydrogen",
        usage=UsageTokens(input_tokens=10, output_tokens=5, total_tokens=15),
        latency_ms=10.0,
    )
    assert rec_default.is_batch is False

    prices = PriceTable(
        prices={
            "gemini-4-hydrogen": ModelPrice(
                model="gemini-4-hydrogen",
                input_per_mtok=2.0,
                output_per_mtok=10.0,
                thinking_per_mtok=10.0,
                batch_discount=0.5,
            ),
            "custom-batch": ModelPrice(
                model="custom-batch",
                input_per_mtok=4.0,
                output_per_mtok=12.0,
                batch_discount=0.4,
            ),
        }
    )
    # 1M input @ $2 + 1M output @ $10 = $12 standard, $6 batch
    std = prices.cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000)
    batch = prices.cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000, is_batch=True)
    assert std == pytest.approx(12.0)
    assert batch == pytest.approx(6.0)
    assert prices.compute_cost("custom-batch", 1_000_000, 0, is_batch=True) == pytest.approx(1.6)

    flush_path = tmp_path / "ledger.jsonl"
    ledger = CostLedger(prices=prices, flush_path=flush_path)
    ledger.record(
        stage=LLMStage.TRANSCRIBE,
        model="gemini-4-hydrogen",
        usage=UsageTokens(input_tokens=500_000, output_tokens=100_000, total_tokens=600_000),
        latency_ms=250.0,
        is_batch=True,
    )
    # Standard: 0.5*$2 + 0.1*$10 = $2.00; Batch (0.5x): $1.00
    assert ledger.total_usd == pytest.approx(1.0)
    recs = ledger.get_records()
    assert len(recs) == 1
    assert recs[0].is_batch is True
    assert recs[0].metadata["is_batch"] is True
    assert recs[0].metadata["cost_usd"] == pytest.approx(1.0)

    first_line = json.loads(flush_path.read_text(encoding="utf-8").splitlines()[0])
    assert first_line["is_batch"] is True
    assert first_line["cost_usd"] == pytest.approx(1.0)


# ===========================================================================
# 3. estimate_batch_cost & BudgetGuard.check_before_batch
# ===========================================================================


def test_estimate_batch_cost_and_budget_guard_check_before_batch() -> None:
    prices = PriceTable(
        prices={
            "gemini-4-hydrogen": ModelPrice(
                model="gemini-4-hydrogen",
                input_per_mtok=1.50,
                output_per_mtok=7.50,
                thinking_per_mtok=7.50,
                batch_discount=0.5,
            )
        }
    )
    assert estimate_batch_cost([], prices) == 0.0

    reqs = [
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            parts=[TextPart(text="x" * 4000)],
            metadata={"est_input_tokens": 1_000_000, "est_output_tokens": 0, "est_thinking_tokens": 0},
        )
    ]
    # 1M input @ $1.50 * 0.5 batch_discount = $0.75
    est = estimate_batch_cost(reqs, prices)
    assert est == pytest.approx(0.75)

    unpriced_reqs = [
        LLMRequest(stage=LLMStage.STRUCTURE, model="unpriced-model-x", parts=[TextPart(text="hi")])
    ]
    assert estimate_batch_cost(unpriced_reqs, prices) is None

    ledger = CostLedger(prices=prices)
    guard = BudgetGuard(cap_usd=1.00, max_calls=5)
    # Within cap ($0.75 <= $1.00, 1 <= 5) -> ok
    guard.check_before_batch(ledger, est_usd=est, models=["gemini-4-hydrogen"])

    # Exceeds cap ($0.75 + $0.50 > $1.00) -> BudgetExceeded
    ledger.record(
        LLMStage.FINGERPRINT,
        "gemini-4-hydrogen",
        UsageTokens(input_tokens=1_000_000, output_tokens=0, total_tokens=1_000_000),
        10.0,
        is_batch=True,  # +$0.75
    )
    with pytest.raises(BudgetExceeded) as exc_info:
        guard.check_before_batch(ledger, est_usd=0.50, models=["gemini-4-hydrogen"])
    assert exc_info.value.details["breach"] == "spend_cap_usd"

    # Unpriced model under USD cap -> BudgetUnpriced
    clean_ledger = CostLedger(prices=prices)
    with pytest.raises(BudgetUnpriced):
        guard.check_before_batch(clean_ledger, est_usd=None, models=["unpriced-model-x"])

    # Exceeds max_calls -> BudgetExceeded
    call_guard = BudgetGuard(max_calls=2)
    with pytest.raises(BudgetExceeded) as call_exc:
        call_guard.check_before_batch(clean_ledger, est_usd=0.0, models=["m1", "m2", "m3"])
    assert call_exc.value.details["breach"] == "max_calls"


@pytest.mark.asyncio
async def test_genai_client_batch_trips_guard_before_submission() -> None:
    prices = PriceTable(
        prices={
            "gemini-4-hydrogen": ModelPrice(
                model="gemini-4-hydrogen",
                input_per_mtok=10.0,
                output_per_mtok=10.0,
                batch_discount=0.5,
            )
        }
    )
    guard = BudgetGuard(cap_usd=0.01)
    ledger = CostLedger(prices=prices, guard=guard)
    fake_sdk = MagicMock()
    fake_sdk.aio.batches.create = AsyncMock(
        side_effect=AssertionError("batches.create must not be called when BudgetGuard trips!")
    )
    client = GenAIClient(
        api_key="test-key",
        genai_client=fake_sdk,
        ledger=ledger,
        guard=guard,
        use_batch_api=True,
    )
    reqs = [
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            parts=[TextPart(text="hello")],
            metadata={"est_input_tokens": 100_000, "est_output_tokens": 100_000},
        )
    ]
    with pytest.raises(BudgetExceeded):
        await client.generate_batch(reqs)
    fake_sdk.aio.batches.create.assert_not_called()


# ===========================================================================
# 4. GeminiBatchRunner: Inline vs JSONL Upload Routing & Mocked Polling
# ===========================================================================


@pytest.mark.asyncio
async def test_gemini_batch_runner_inline_polling_order_and_ledger() -> None:
    from google.genai import types

    prices = PriceTable(
        prices={
            "gemini-4-hydrogen": ModelPrice(
                model="gemini-4-hydrogen",
                input_per_mtok=2.0,
                output_per_mtok=10.0,
                batch_discount=0.5,
            )
        }
    )
    ledger = CostLedger(prices=prices)

    fake_sdk = MagicMock()
    fake_sdk.aio.files.upload = AsyncMock()

    # Pending -> Running -> Succeeded (out-of-order inlined responses to test alignment by request_id)
    pending_job = SimpleNamespace(name="batches/job_inline_1", state=types.JobState.JOB_STATE_PENDING, dest=None)
    running_job = SimpleNamespace(name="batches/job_inline_1", state=types.JobState.JOB_STATE_RUNNING, dest=None)
    inlined_resps = [
        types.InlinedResponse(
            metadata={"request_id": "req_00001"},
            response=types.GenerateContentResponse(
                candidates=[
                    types.Candidate(
                        content=types.Content(
                            role="model",
                            parts=[types.Part.from_text(text='{"title": "Brownies", "servings": 9}')],
                        ),
                        finish_reason=types.FinishReason.STOP,
                    )
                ],
                usage_metadata=types.GenerateContentResponseUsageMetadata(
                    prompt_token_count=1_000_000,
                    candidates_token_count=0,
                    total_token_count=1_000_000,
                ),
            ),
        ),
        types.InlinedResponse(
            metadata={"request_id": "req_00000"},
            response=types.GenerateContentResponse(
                candidates=[
                    types.Candidate(
                        content=types.Content(
                            role="model",
                            parts=[types.Part.from_text(text='{"title": "Chili", "servings": 6}')],
                        ),
                        finish_reason=types.FinishReason.STOP,
                    )
                ],
                usage_metadata=types.GenerateContentResponseUsageMetadata(
                    prompt_token_count=1_000_000,
                    candidates_token_count=0,
                    total_token_count=1_000_000,
                ),
            ),
        ),
    ]
    done_job = SimpleNamespace(
        name="batches/job_inline_1",
        state=types.JobState.JOB_STATE_SUCCEEDED,
        dest=SimpleNamespace(inlined_responses=inlined_resps, file_name=None),
    )

    fake_sdk.aio.batches.create = AsyncMock(return_value=pending_job)
    fake_sdk.aio.batches.get = AsyncMock(side_effect=[running_job, done_job])

    created_callbacks: List[tuple[str, List[str]]] = []
    client = GenAIClient(
        api_key="test-key",
        genai_client=fake_sdk,
        ledger=ledger,
        use_batch_api=True,
        on_job_created=lambda jname, rids: created_callbacks.append((jname, list(rids))),
    )

    # Speed up polling in test by patching asyncio.sleep inside batch module
    reqs = [
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            system_instruction="Extract JSON.",
            parts=[TextPart(text="Chili recipe")],
            response_model=SampleRecipeOut,
        ),
        LLMRequest(
            stage=LLMStage.STRUCTURE,
            model="gemini-4-hydrogen",
            system_instruction="Extract JSON.",
            parts=[TextPart(text="Brownies recipe")],
            response_model=SampleRecipeOut,
        ),
    ]
    with patch("recipeboxer.ai.batch.asyncio.sleep", new=AsyncMock()) as mock_sleep:
        resps = await client.generate_batch(reqs)

    assert [r.parsed.title for r in resps] == ["Chili", "Brownies"]
    assert resps[0].parsed.servings == 6
    assert resps[1].parsed.servings == 9

    fake_sdk.aio.files.upload.assert_not_called()
    create_kwargs = fake_sdk.aio.batches.create.call_args.kwargs
    assert create_kwargs["model"] == "gemini-4-hydrogen"
    assert isinstance(create_kwargs["src"], list)
    assert len(create_kwargs["src"]) == 2
    assert isinstance(create_kwargs["src"][0], types.InlinedRequest)

    assert created_callbacks == [("batches/job_inline_1", ["req_00000", "req_00001"])]
    assert fake_sdk.aio.batches.get.call_count == 2
    assert mock_sleep.call_count == 2
    # Verify exponential backoff delays (2.0s -> 3.0s)
    assert mock_sleep.call_args_list[0].args[0] == pytest.approx(2.0)
    assert mock_sleep.call_args_list[1].args[0] == pytest.approx(3.0)

    # Each call had 1M input tokens @ $2/MTok * 0.5 batch_discount = $1.00 => total $2.00
    assert ledger.total_usd == pytest.approx(2.0)
    assert all(rec.is_batch is True for rec in ledger.get_records())


@pytest.mark.asyncio
async def test_gemini_batch_runner_jsonl_upload_over_10mb() -> None:
    from google.genai import types

    assert DEFAULT_INLINE_LIMIT_BYTES == 10 * 1024 * 1024

    fake_sdk = MagicMock()
    uploaded_file_contents: List[str] = []

    async def mock_upload(*, file: str, config: Any = None) -> Any:
        uploaded_file_contents.append(Path(file).read_text(encoding="utf-8"))
        return SimpleNamespace(name="files/batch_input_999")

    fake_sdk.aio.files.upload = AsyncMock(side_effect=mock_upload)

    output_jsonl = "\n".join([
        json.dumps({
            "key": "req_00000",
            "response": {
                "candidates": [{"content": {"parts": [{"text": '{"title": "Huge Pie", "servings": 8}'}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 20, "totalTokenCount": 520},
            },
        })
    ]).encode("utf-8")
    fake_sdk.aio.files.download = AsyncMock(return_value=output_jsonl)

    done_job = SimpleNamespace(
        name="batches/job_file_999",
        state=types.JobState.JOB_STATE_SUCCEEDED,
        dest=SimpleNamespace(inlined_responses=None, file_name="files/batch_output_999"),
    )
    fake_sdk.aio.batches.create = AsyncMock(return_value=done_job)

    ledger = InMemoryUsageLedger()
    runner = GeminiBatchRunner(fake_sdk, ledger=ledger)

    # > 10 MB payload to trigger the real DEFAULT_INLINE_LIMIT_BYTES threshold
    large_text = "A" * (10 * 1024 * 1024 + 512)
    req = LLMRequest(
        stage=LLMStage.STRUCTURE,
        model="gemini-4-hydrogen",
        parts=[TextPart(text=large_text), ImagePart(data=b"\x89PNG\r\n\x1a\n")],
        response_model=SampleRecipeOut,
    )

    resps = await runner.run_batch([req])
    assert len(resps) == 1
    assert isinstance(resps[0].parsed, SampleRecipeOut)
    assert resps[0].parsed.title == "Huge Pie"
    assert resps[0].usage.input_tokens == 500

    fake_sdk.aio.files.upload.assert_called_once()
    assert len(uploaded_file_contents) == 1
    uploaded_line = json.loads(uploaded_file_contents[0].strip())
    assert uploaded_line["key"] == "req_00000"
    assert "generationConfig" in uploaded_line["request"]
    assert uploaded_line["request"]["generationConfig"]["responseMimeType"] == "application/json"

    create_kwargs = fake_sdk.aio.batches.create.call_args.kwargs
    assert create_kwargs["src"] == "files/batch_input_999"
    fake_sdk.aio.files.download.assert_called_once_with(file="files/batch_output_999")
    assert ledger.get_records()[0].is_batch is True


@pytest.mark.asyncio
async def test_gemini_batch_runner_failed_job_raises() -> None:
    from google.genai import types

    fake_sdk = MagicMock()
    failed_job = SimpleNamespace(
        name="batches/job_fail",
        state=types.JobState.JOB_STATE_FAILED,
        error=SimpleNamespace(message="Quota error"),
        dest=None,
    )
    fake_sdk.aio.batches.create = AsyncMock(return_value=failed_job)
    runner = GeminiBatchRunner(fake_sdk)

    req = LLMRequest(stage=LLMStage.FINGERPRINT, model="gemini-4-hydrogen", parts=[TextPart(text="x")])
    with pytest.raises(StageUnavailableError) as exc_info:
        await runner.run_batch([req])
    assert "Quota error" in str(exc_info.value)


# ===========================================================================
# 5. SessionStore batch_jobs Persistence
# ===========================================================================


@pytest.mark.asyncio
async def test_session_store_batch_job_persistence(tmp_path: Path) -> None:
    store = SessionStore(db_path=tmp_path / "sessions.db")
    try:
        store.save_session("sess_batch_1", state="EXTRACTING")
        store.save_batch_job(
            session_id="sess_batch_1",
            job_name="batches/job_123",
            request_ids=["req_0", "req_1"],
            state="JOB_STATE_PENDING",
            stage="STRUCTURE",
            model="gemini-4-hydrogen",
            metadata={"count": 2},
        )
        jobs = store.get_batch_jobs("sess_batch_1")
        assert len(jobs) == 1
        assert jobs[0]["job_name"] == "batches/job_123"
        assert jobs[0]["state"] == "JOB_STATE_PENDING"
        assert jobs[0]["request_ids"] == ["req_0", "req_1"]
        assert jobs[0]["stage"] == "STRUCTURE"
        assert jobs[0]["model"] == "gemini-4-hydrogen"
        assert jobs[0]["metadata"] == {"count": 2}

        # Update state via upsert
        await store.asave_batch_job(
            "sess_batch_1",
            "batches/job_123",
            ["req_0", "req_1"],
            "JOB_STATE_SUCCEEDED",
        )
        jobs_after = await store.aget_batch_jobs("sess_batch_1")
        assert len(jobs_after) == 1
        assert jobs_after[0]["state"] == "JOB_STATE_SUCCEEDED"

        # Deleting session cascades to batch_jobs
        assert store.delete_session("sess_batch_1") is True
        assert store.get_batch_jobs("sess_batch_1") == []
    finally:
        store.close()


# ===========================================================================
# 6. Settings, Models, & CLI --batch Parsing / Forwarding
# ===========================================================================


def test_settings_and_models_have_use_batch_api_default_false(tmp_path: Path) -> None:
    assert Settings().use_batch_api is False
    assert Settings(use_batch_api=True).use_batch_api is True
    assert UserSettings().use_batch_api is False
    assert PipelineStartRequest(scans_dir="/tmp").use_batch_api is False
    assert IngestionConfig().use_batch_api is False

    store = SettingsStore(config_dir=tmp_path)
    assert store.get_public_settings_dict()["use_batch_api"] is False
    store.update_settings({"use_batch_api": True})
    assert store.get_public_settings_dict()["use_batch_api"] is True

    reloaded = SettingsStore(config_dir=tmp_path)
    assert reloaded.get_settings().use_batch_api is True


def test_cli_analyze_batch_flag_parsing_and_forwarding(tmp_path: Path) -> None:
    parser = create_analyze_parser()
    args_default = parser.parse_args(["--input", "/cards", "--out", "/tmp/out.json"])
    assert args_default.batch is False

    args_batch = parser.parse_args(["--input", "/cards", "--out", "/tmp/out.json", "--batch"])
    assert args_batch.batch is True

    with patch("recipeboxer.headless.run_headless_analysis", new=AsyncMock(return_value={"status": "ok"})) as mock_run:
        rc = cli_main([
            "analyze",
            "--input", str(tmp_path),
            "--out", str(tmp_path / "out.json"),
            "--batch",
        ])
    assert rc == 0
    mock_run.assert_awaited_once()
    assert mock_run.call_args.kwargs["use_batch_api"] is True
