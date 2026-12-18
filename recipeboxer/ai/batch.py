"""Gemini Batch API runner for offline-capable, 0.5x discounted batch inference."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from recipeboxer.ai.client import (
    ImagePart,
    LLMRequest,
    LLMResponse,
    TextPart,
    UsageLedger,
    _extract_json_text,
    build_generate_config,
    build_sdk_contents,
    create_stage_error,
    extract_finish_reason,
    extract_raw_text,
    extract_usage_tokens,
)
from recipeboxer.models.failures import FailureReason

logger = logging.getLogger(__name__)

DEFAULT_INLINE_LIMIT_BYTES = 10 * 1024 * 1024  # 10 MB

_TERMINAL_SUCCESS_STATES = frozenset({
    "JOB_STATE_SUCCEEDED",
    "JOB_STATE_PARTIALLY_SUCCEEDED",
})
_TERMINAL_FAILURE_STATES = frozenset({
    "JOB_STATE_FAILED",
    "JOB_STATE_CANCELLED",
    "JOB_STATE_EXPIRED",
})
_TERMINAL_STATES = _TERMINAL_SUCCESS_STATES | _TERMINAL_FAILURE_STATES


def _state_name(state: Any) -> str:
    if state is None:
        return "JOB_STATE_UNSPECIFIED"
    return state.value if hasattr(state, "value") else str(state)


def _serialize_request_dict(request: LLMRequest) -> Dict[str, Any]:
    """Serializes an LLMRequest into the Gemini Batch JSONL 'request' payload dict."""
    parts_json: List[Dict[str, Any]] = []
    for part in request.parts:
        if isinstance(part, TextPart):
            parts_json.append({"text": part.text})
        elif isinstance(part, ImagePart):
            b64 = base64.b64encode(part.data).decode("ascii")
            parts_json.append({
                "inlineData": {
                    "data": b64,
                    "mimeType": part.get_sniffed_mime_type(),
                }
            })

    req_dict: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts_json}],
    }
    if request.system_instruction:
        req_dict["systemInstruction"] = {"parts": [{"text": request.system_instruction}]}

    gen_cfg: Dict[str, Any] = {}
    if request.temperature is not None:
        gen_cfg["temperature"] = float(request.temperature)
    if request.max_output_tokens is not None:
        gen_cfg["maxOutputTokens"] = int(request.max_output_tokens)
    if request.thinking_budget is not None:
        gen_cfg["thinkingConfig"] = {"thinkingBudget": int(request.thinking_budget)}

    if request.response_model is not None:
        gen_cfg["responseMimeType"] = "application/json"
        try:
            from google.genai import _transformers as t

            schema_obj = t.t_schema(None, request.response_model)
            if schema_obj is not None:
                gen_cfg["responseSchema"] = schema_obj.model_dump(
                    exclude_none=True,
                    mode="json",
                    by_alias=True,
                )
        except Exception:
            gen_cfg["responseJsonSchema"] = request.response_model.model_json_schema()

    if gen_cfg:
        req_dict["generationConfig"] = gen_cfg

    return req_dict


def _build_inlined_request(request: LLMRequest, request_id: str) -> Any:
    """Builds a google.genai.types.InlinedRequest from an LLMRequest."""
    from google.genai import types

    return types.InlinedRequest(
        model=request.model,
        contents=build_sdk_contents(request),
        config=build_generate_config(request),
        metadata={"request_id": request_id},
    )


def _parse_single_response(
    request: LLMRequest,
    raw_response: Any,
    latency_ms: float,
    req_fingerprint: str,
) -> LLMResponse[Any]:
    """Converts a raw batch item response into a validated LLMResponse."""
    usage = extract_usage_tokens(raw_response)
    finish_reason = extract_finish_reason(raw_response)
    raw_text = extract_raw_text(raw_response)

    parsed: Any = None
    if request.response_model is not None:
        sdk_parsed = (
            raw_response.get("parsed")
            if isinstance(raw_response, dict)
            else getattr(raw_response, "parsed", None)
        )
        if sdk_parsed is not None and isinstance(sdk_parsed, request.response_model):
            parsed = sdk_parsed
        else:
            if not (raw_text or "").strip():
                raise create_stage_error(
                    request.stage,
                    f"Batch item returned an empty response (finish_reason={finish_reason})",
                    reason=FailureReason.INVALID_RESPONSE,
                    retryable=True,
                    details={
                        "raw_text": "",
                        "empty_response": True,
                        "finish_reason": finish_reason,
                        "model": request.model,
                    },
                )
            json_str = _extract_json_text(raw_text)
            try:
                json_obj = json.loads(json_str)
            except json.JSONDecodeError as exc:
                raise create_stage_error(
                    request.stage,
                    f"Batch model response is not valid JSON: {exc}",
                    reason=FailureReason.INVALID_RESPONSE,
                    details={"raw_text": raw_text[:500], "json_error": str(exc)},
                ) from exc

            try:
                parsed = request.response_model.model_validate(json_obj)
            except Exception as exc:
                raise create_stage_error(
                    request.stage,
                    f"Batch model response failed Pydantic schema validation: {exc}",
                    reason=FailureReason.SCHEMA_VALIDATION,
                    details={"raw_text": raw_text[:500], "validation_error": str(exc)},
                ) from exc

    return LLMResponse(
        parsed=parsed,
        raw_text=raw_text,
        usage=usage,
        model=request.model,
        latency_ms=latency_ms,
        attempts=1,
        finish_reason=finish_reason,
        request_fingerprint=req_fingerprint,
    )


class GeminiBatchRunner:
    """Executes LLMRequest batches via the Google Gemini Batch API (50% cost discount)."""

    def __init__(
        self,
        genai_client: Any,
        *,
        ledger: Optional[UsageLedger] = None,
        guard: Optional[Any] = None,
        inline_limit_bytes: int = DEFAULT_INLINE_LIMIT_BYTES,
        poll_initial_delay_s: float = 2.0,
        poll_max_delay_s: float = 60.0,
        poll_backoff_factor: float = 1.5,
        poll_timeout_s: float = 3600.0,
        display_name: Optional[str] = None,
        on_job_created: Optional[Callable[[str, List[str]], Any]] = None,
    ) -> None:
        self._client = genai_client
        self.ledger = ledger
        self.guard = guard
        self.inline_limit_bytes = max(0, int(inline_limit_bytes))
        self.poll_initial_delay_s = max(0.0, float(poll_initial_delay_s))
        self.poll_max_delay_s = max(self.poll_initial_delay_s, float(poll_max_delay_s))
        self.poll_backoff_factor = max(1.0, float(poll_backoff_factor))
        self.poll_timeout_s = max(0.0, float(poll_timeout_s))
        self.display_name = display_name
        self.on_job_created = on_job_created

    async def _invoke_on_job_created(
        self,
        callback: Optional[Callable[[str, List[str]], Any]],
        job_name: str,
        request_ids: List[str],
    ) -> None:
        if callback is None:
            return
        res = callback(job_name, request_ids)
        if inspect.isawaitable(res):
            await res

    def _check_budget_before_batch(self, requests: Sequence[LLMRequest]) -> None:
        eff_guard = self.guard
        if eff_guard is None and hasattr(self.ledger, "guard"):
            eff_guard = getattr(self.ledger, "guard", None)
        if eff_guard is not None and self.ledger is not None and hasattr(eff_guard, "check_before_batch"):
            from recipeboxer.ai.cost import estimate_batch_cost

            prices = getattr(self.ledger, "prices", None)
            est_usd = estimate_batch_cost(requests, prices) if prices is not None else 0.0
            eff_guard.check_before_batch(
                self.ledger,
                est_usd=est_usd,
                models=[r.model for r in requests],
                n_requests=len(requests),
            )

    async def run_batch(
        self,
        requests: Sequence[LLMRequest],
        *,
        on_job_created: Optional[Callable[[str, List[str]], Any]] = None,
        allow_partial_errors: bool = False,
    ) -> List[Any]:
        """Submits requests to Gemini Batch API, polls to completion, and returns ordered LLMResponses.

        When ``allow_partial_errors`` is True, per-item errors (failed items, missing payloads, or
        parse/schema errors) are returned as Exception instances in their corresponding slots instead
        of aborting the entire batch.
        """
        if not requests:
            return []

        self._check_budget_before_batch(requests)
        eff_callback = on_job_created if on_job_created is not None else self.on_job_created

        # Group by model while preserving original request indices for order reconstruction.
        grouped: Dict[str, List[Tuple[int, LLMRequest]]] = {}
        for idx, req in enumerate(requests):
            grouped.setdefault(req.model, []).append((idx, req))

        ordered_responses: List[Optional[Any]] = [None] * len(requests)
        for model_name, indexed_reqs in grouped.items():
            sub_requests = [r for _, r in indexed_reqs]
            sub_responses = await self._run_single_model_batch(
                model_name=model_name,
                requests=sub_requests,
                on_job_created=eff_callback,
                allow_partial_errors=allow_partial_errors,
            )
            for (orig_idx, _), resp in zip(indexed_reqs, sub_responses):
                ordered_responses[orig_idx] = resp

        return [r for r in ordered_responses if r is not None]

    async def _run_single_model_batch(
        self,
        *,
        model_name: str,
        requests: Sequence[LLMRequest],
        on_job_created: Optional[Callable[[str, List[str]], Any]],
        allow_partial_errors: bool = False,
    ) -> List[Any]:
        from google.genai import types

        start_time = time.monotonic()
        request_ids: List[str] = []
        jsonl_lines: List[str] = []
        total_jsonl_bytes = 0

        for idx, req in enumerate(requests):
            req_id = str((req.metadata or {}).get("request_id") or f"req_{idx:05d}")
            request_ids.append(req_id)
            line_obj = {"key": req_id, "request": _serialize_request_dict(req)}
            line_str = json.dumps(line_obj, ensure_ascii=False)
            jsonl_lines.append(line_str)
            total_jsonl_bytes += len(line_str.encode("utf-8")) + 1

        use_file_upload = total_jsonl_bytes > self.inline_limit_bytes
        config = types.CreateBatchJobConfig(display_name=self.display_name)

        if not use_file_upload:
            src: Any = [_build_inlined_request(req, req_id) for req, req_id in zip(requests, request_ids)]
            job = await self._client.aio.batches.create(
                model=model_name,
                src=src,
                config=config,
            )
        else:
            jsonl_payload = ("\n".join(jsonl_lines) + "\n").encode("utf-8")
            tmp_path: Optional[Path] = None
            try:
                with tempfile.NamedTemporaryFile(mode="wb", suffix=".jsonl", delete=False) as tf:
                    tf.write(jsonl_payload)
                    tmp_path = Path(tf.name)
                uploaded = await self._client.aio.files.upload(
                    file=str(tmp_path),
                    config=types.UploadFileConfig(mime_type="jsonl"),
                )
            finally:
                if tmp_path is not None and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

            uploaded_ref = getattr(uploaded, "name", None) or getattr(uploaded, "uri", None) or str(uploaded)
            job = await self._client.aio.batches.create(
                model=model_name,
                src=uploaded_ref,
                config=config,
            )

        job_name = getattr(job, "name", None) or ""
        await self._invoke_on_job_created(on_job_created, job_name, request_ids)

        job = await self._poll_until_terminal(job, job_name, requests[0])
        total_latency_ms = (time.monotonic() - start_time) * 1000.0
        per_item_latency_ms = total_latency_ms / max(1, len(requests))

        raw_items = await self._extract_job_items(job, requests[0])
        matched_items = self._align_responses(raw_items, request_ids, requests[0])

        results: List[Any] = []
        for req, item in zip(requests, matched_items):
            err = item.get("error") if isinstance(item, dict) else getattr(item, "error", None)
            if err is not None:
                err_msg = err.get("message") if isinstance(err, dict) else getattr(err, "message", str(err))
                item_exc = create_stage_error(
                    req.stage,
                    f"Batch item failed: {err_msg}",
                    reason=FailureReason.MODEL_UNAVAILABLE,
                    retryable=True,
                    details={"job_name": job_name, "error": str(err)},
                )
                if allow_partial_errors:
                    results.append(item_exc)
                    continue
                raise item_exc

            raw_resp = item.get("response") if isinstance(item, dict) else getattr(item, "response", None)
            if raw_resp is None:
                missing_exc = create_stage_error(
                    req.stage,
                    f"Batch item missing response payload in job '{job_name}'",
                    reason=FailureReason.INVALID_RESPONSE,
                    details={"job_name": job_name},
                )
                if allow_partial_errors:
                    results.append(missing_exc)
                    continue
                raise missing_exc

            req_fp = req.compute_fingerprint()
            if allow_partial_errors:
                raw_usage = extract_usage_tokens(raw_resp)
                if self.ledger is not None:
                    self.ledger.record(
                        stage=req.stage,
                        model=req.model,
                        usage=raw_usage,
                        latency_ms=per_item_latency_ms,
                        request_fingerprint=req_fp,
                        attempts=1,
                        metadata=req.metadata,
                        is_batch=True,
                    )
                try:
                    llm_resp = _parse_single_response(req, raw_resp, per_item_latency_ms, req_fp)
                except Exception as parse_exc:
                    results.append(parse_exc)
                    continue
                results.append(llm_resp)
            else:
                llm_resp = _parse_single_response(req, raw_resp, per_item_latency_ms, req_fp)
                if self.ledger is not None:
                    self.ledger.record(
                        stage=req.stage,
                        model=req.model,
                        usage=llm_resp.usage,
                        latency_ms=per_item_latency_ms,
                        request_fingerprint=req_fp,
                        attempts=llm_resp.attempts,
                        metadata=req.metadata,
                        is_batch=True,
                    )
                results.append(llm_resp)

        return results

    async def _poll_until_terminal(self, job: Any, job_name: str, first_req: LLMRequest) -> Any:
        state_str = _state_name(getattr(job, "state", None))
        delay = self.poll_initial_delay_s
        poll_start = time.monotonic()

        while state_str not in _TERMINAL_STATES:
            if (time.monotonic() - poll_start) > self.poll_timeout_s:
                raise create_stage_error(
                    first_req.stage,
                    f"Batch job '{job_name}' timed out after {self.poll_timeout_s:.1f}s (last state={state_str})",
                    reason=FailureReason.TIMEOUT,
                    retryable=True,
                    details={"job_name": job_name, "state": state_str},
                )
            if delay > 0:
                await asyncio.sleep(delay)
            delay = min(self.poll_max_delay_s, delay * self.poll_backoff_factor)
            job = await self._client.aio.batches.get(name=job_name)
            state_str = _state_name(getattr(job, "state", None))

        if state_str in _TERMINAL_FAILURE_STATES:
            err = getattr(job, "error", None)
            err_msg = getattr(err, "message", None) or (str(err) if err else f"Batch job ended in state {state_str}")
            raise create_stage_error(
                first_req.stage,
                f"Batch job '{job_name}' failed ({state_str}): {err_msg}",
                reason=FailureReason.MODEL_UNAVAILABLE,
                retryable=state_str == "JOB_STATE_EXPIRED",
                details={"job_name": job_name, "state": state_str, "error": str(err) if err else None},
            )

        return job

    async def _extract_job_items(self, job: Any, first_req: LLMRequest) -> List[Any]:
        dest = getattr(job, "dest", None)
        if dest is not None:
            inlined = getattr(dest, "inlined_responses", None)
            if inlined is not None:
                return list(inlined)
            file_name = getattr(dest, "file_name", None)
            if file_name:
                raw_bytes = await self._client.aio.files.download(file=file_name)
                if isinstance(raw_bytes, (bytes, bytearray)):
                    text = bytes(raw_bytes).decode("utf-8")
                else:
                    text = str(raw_bytes or "")
                items: List[Dict[str, Any]] = []
                for line in text.splitlines():
                    stripped = line.strip()
                    if stripped:
                        items.append(json.loads(stripped))
                return items

        direct_inlined = getattr(job, "inlined_responses", None)
        if direct_inlined is not None:
            return list(direct_inlined)

        raise create_stage_error(
            first_req.stage,
            f"Completed batch job '{getattr(job, 'name', '')}' produced neither inlined_responses nor output file",
            reason=FailureReason.INVALID_RESPONSE,
            details={"job_name": getattr(job, "name", "")},
        )

    @staticmethod
    def _align_responses(
        raw_items: List[Any],
        request_ids: List[str],
        first_req: LLMRequest,
    ) -> List[Any]:
        if len(raw_items) != len(request_ids):
            raise create_stage_error(
                first_req.stage,
                f"Batch response count mismatch: expected {len(request_ids)}, got {len(raw_items)}",
                reason=FailureReason.INVALID_RESPONSE,
                details={"expected": len(request_ids), "actual": len(raw_items)},
            )

        by_id: Dict[str, Any] = {}
        for item in raw_items:
            item_key: Optional[str] = None
            if isinstance(item, dict):
                raw_k = item.get("key") or (item.get("metadata") or {}).get("request_id")
                if raw_k is not None:
                    item_key = str(raw_k)
            else:
                meta = getattr(item, "metadata", None)
                if isinstance(meta, dict) and meta.get("request_id") is not None:
                    item_key = str(meta["request_id"])
            if item_key is not None:
                by_id[item_key] = item

        if len(by_id) == len(request_ids) and all(rid in by_id for rid in request_ids):
            return [by_id[rid] for rid in request_ids]
        return raw_items


__all__ = [
    "DEFAULT_INLINE_LIMIT_BYTES",
    "GeminiBatchRunner",
]
