"""Recipe structuring pass (WP-XA, X5).

Transforms verbatim multi-face transcripts and card images into validated Recipe Schema v2.
Adheres strictly to WAVE 5 Contracts §2 and REMEDIATION_PLAN.md §8.3:
- Transcript + images -> schema v2 Recipe via structured LLM generation
- Never invent quantities (missing amounts remain null)
- original_text verbatim from transcript
- Accurate source_face attribution per line and step
- Legibility classification and illegible_spans populated from transcript markers
- Multi-face section and instruction continuity
- Advertisement, clipping, and extraneous noise routed to notes
- title_is_inferred accurately set when no visible title exists on the card
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Union

from recipeboxer.ai.client import (
    ImagePart,
    LLMClient,
    LLMRequest,
    LLMStage,
    TextPart,
    _extract_json_text,
)
from recipeboxer.config import Settings, get_settings
from recipeboxer.extraction.image_prep import PreparedFace
from recipeboxer.extraction.transcribe import Transcript
from recipeboxer.models.failures import (
    BudgetExceeded,
    ExtractionUnavailable,
    FailureReason,
    StageUnavailableError,
)
from recipeboxer.models.recipe import (
    IllegibleSpan,
    IngredientLine,
    Legibility,
    Recipe,
    RecipeSection,
    RecipeStructureResponse,
    RecipeWarning,
    Step,
    TextSpan,
)
from recipeboxer.prompts import PromptRecord, get_prompt

logger = logging.getLogger(__name__)

PROMPT_STRUCTURE = "structure_v1"


def _format_transcript_text(transcript: Transcript) -> str:
    """Formats multi-face transcript into structured text for structuring prompt."""
    blocks: List[str] = []
    for face in transcript.faces:
        face_num = face.face_index + 1
        lines = [f"=== Face {face_num} (index {face.face_index}) ==="]
        lines.append("--- Verbatim Card Text ---")
        lines.append(face.text or "(no text)")

        if face.margin_notes:
            lines.append("--- Margin Notes & Annotations ---")
            for note in face.margin_notes:
                lines.append(f"- {note}")

        if face.illegible_spans:
            lines.append("--- Illegible / Damaged Spans ---")
            for span in face.illegible_spans:
                guess = f" (guess: '{span.text_guess}')" if span.text_guess else ""
                lines.append(f"- reason: {span.reason}{guess}")

        if face.crossed_out:
            lines.append("--- Crossed-Out Text ---")
            for co in face.crossed_out:
                lines.append(f"- {co}")

        blocks.append("\n".join(lines))

    return "\n\n".join(blocks)


_FROM_DIRECTIONS_SUFFIX_RE = re.compile(
    r"\s*\(\s*from\s+directions(?:\s*;\s*no\s+amount\s+specified)?\s*\)\s*$",
    re.IGNORECASE,
)
_CROSSED_OUT_SPAN_RE = re.compile(r"\[crossed\s*out\s*:[^\]]*\]", re.IGNORECASE)


def _strip_crossed_out(text: Optional[str]) -> str:
    """Removes inline ``[crossed out: ...]`` markers and collapses extra whitespace."""
    if not text:
        return ""
    cleaned = _CROSSED_OUT_SPAN_RE.sub("", text)
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_fully_crossed_out(text: Optional[str]) -> bool:
    """True when ``text`` contains ``[crossed out: ...]`` and no substantive text outside it."""
    if not text or not _CROSSED_OUT_SPAN_RE.search(text):
        return False
    remainder = re.sub(r"[^a-zA-Z0-9]+", "", _strip_crossed_out(text))
    return not remainder


def _postprocess_recipe(
    recipe: Recipe,
    transcript: Transcript,
    n_faces: int,
) -> Recipe:
    """Applies strict schema invariant checks and post-processing."""
    max_face_idx = max(0, n_faces - 1)

    # 1. Title inference inspection
    title_str = recipe.title.strip()
    if "[GUESS]" in title_str or "[inferred]" in title_str.lower():
        title_str = re.sub(r"\[(GUESS|inferred)\]", "", title_str, flags=re.IGNORECASE).strip()
        recipe.title = title_str
        recipe.title_is_inferred = True

    if recipe.title_is_inferred:
        if not any(w.code == "INFERRED_TITLE" for w in recipe.warnings):
            recipe.warnings.append(
                RecipeWarning(
                    code="INFERRED_TITLE",
                    message="Recipe title was inferred from context as no explicit title was visible on the card.",
                    field_path="title",
                )
            )

    # 2. Never invent quantities & source face bounds & legibility markers
    has_illegible = False

    for section in recipe.sections:
        filtered_ingredients = []
        for ing in section.ingredients:
            # Drop visibly crossed-out ingredient lines and strip inline [crossed out: ...] spans
            if _is_fully_crossed_out(ing.original_text) or _is_fully_crossed_out(ing.item):
                continue
            if ing.original_text and _CROSSED_OUT_SPAN_RE.search(ing.original_text):
                ing.original_text = _strip_crossed_out(ing.original_text)
            if ing.item and _CROSSED_OUT_SPAN_RE.search(ing.item):
                ing.item = _strip_crossed_out(ing.item)

            # Strip stray '(from directions...)' annotation leaked into original_text / item
            if ing.original_text:
                m_dir = _FROM_DIRECTIONS_SUFFIX_RE.search(ing.original_text)
                if m_dir:
                    matched_str = m_dir.group(0)
                    cleaned_orig = _FROM_DIRECTIONS_SUFFIX_RE.sub("", ing.original_text).strip()
                    if cleaned_orig:
                        ing.original_text = cleaned_orig
                    if (
                        "no amount specified" in matched_str.lower()
                        and ing.quantity is None
                        and not re.match(r"^\d", cleaned_orig)
                        and not ing.note
                    ):
                        ing.note = "from directions; no amount specified"
            if ing.item and _FROM_DIRECTIONS_SUFFIX_RE.search(ing.item):
                cleaned_item = _FROM_DIRECTIONS_SUFFIX_RE.sub("", ing.item).strip()
                if cleaned_item:
                    ing.item = cleaned_item

            # Nullify fabricated string placeholders for quantity
            if ing.quantity is not None:
                q_clean = str(ing.quantity).strip().lower()
                if q_clean in ("", "null", "none", "n/a", "to taste", "pinch", "dash"):
                    ing.quantity = None

            # Bound source_face
            if ing.source_face is None or ing.source_face < 0 or ing.source_face > max_face_idx:
                ing.source_face = 0

            # Marker inspection on original_text
            orig_lower = ing.original_text.lower()
            if "[illegible" in orig_lower:
                has_illegible = True
                if ing.legibility == Legibility.CLEAR:
                    ing.legibility = Legibility.UNCERTAIN
                if not ing.illegible_spans:
                    for m in re.finditer(r"\[illegible:\s*([^\]]+)\]", ing.original_text, re.IGNORECASE):
                        reason_raw = m.group(1).strip().lower()
                        reason = "ambiguous"
                        for known in ("faded", "torn", "stain", "crossed_out", "ambiguous"):
                            if known in reason_raw:
                                reason = known
                                break
                        ing.illegible_spans.append(IllegibleSpan(reason=reason))

            if ing.legibility in (Legibility.UNCERTAIN, Legibility.ILLEGIBLE):
                has_illegible = True
            filtered_ingredients.append(ing)
        section.ingredients = filtered_ingredients

        filtered_steps = []
        for step in section.steps:
            # Drop visibly crossed-out steps and strip inline [crossed out: ...] spans
            if _is_fully_crossed_out(step.original_text) or _is_fully_crossed_out(step.text):
                continue
            if step.original_text and _CROSSED_OUT_SPAN_RE.search(step.original_text):
                step.original_text = _strip_crossed_out(step.original_text)
            if step.text and _CROSSED_OUT_SPAN_RE.search(step.text):
                step.text = _strip_crossed_out(step.text)

            # Bound source_face
            if step.source_face is None or step.source_face < 0 or step.source_face > max_face_idx:
                step.source_face = 0

            # Marker inspection on step original_text
            orig_lower = step.original_text.lower()
            if "[illegible" in orig_lower:
                has_illegible = True
                if step.legibility == Legibility.CLEAR:
                    step.legibility = Legibility.UNCERTAIN
                if not step.illegible_spans:
                    for m in re.finditer(r"\[illegible:\s*([^\]]+)\]", step.original_text, re.IGNORECASE):
                        reason_raw = m.group(1).strip().lower()
                        reason = "ambiguous"
                        for known in ("faded", "torn", "stain", "crossed_out", "ambiguous"):
                            if known in reason_raw:
                                reason = known
                                break
                        step.illegible_spans.append(IllegibleSpan(reason=reason))

            if step.legibility in (Legibility.UNCERTAIN, Legibility.ILLEGIBLE):
                has_illegible = True
            filtered_steps.append(step)
        section.steps = filtered_steps

    # 3. Add ILLEGIBLE_CONTENT warning if illegibility detected
    if has_illegible and not any(w.code == "ILLEGIBLE_CONTENT" for w in recipe.warnings):
        recipe.warnings.append(
            RecipeWarning(
                code="ILLEGIBLE_CONTENT",
                message="Recipe text contains illegible, faded, or torn segments flagged during transcription.",
                field_path="sections",
            )
        )

    # 4. Integrate transcript margin notes into notes if omitted
    existing_note_texts = {n.text.strip() for n in recipe.notes if n.text}
    for face in transcript.faces:
        for mn in face.margin_notes:
            mn_clean = mn.strip()
            if mn_clean and mn_clean not in existing_note_texts:
                recipe.notes.append(
                    TextSpan(
                        text=mn_clean,
                        kind="margin_note",
                        source_face=face.face_index,
                        confidence=getattr(face, "confidence", None),  # RT3-06: transcript confidence, never a constant
                        legibility=Legibility.CLEAR,
                    )
                )
                existing_note_texts.add(mn_clean)

    return recipe


CLEAN_TRANSCRIPT_MIN_CONF = 0.80


def _is_transcript_clean(transcript: Transcript) -> bool:
    """True when all transcript faces have non-empty text, zero [illegible] spans, and high confidence."""
    if not transcript or not transcript.faces:
        return False
    for face in transcript.faces:
        text = face.text or ""
        if not text.strip():
            return False
        if face.illegible_spans:
            return False
        if "[illegible" in text.lower():
            return False
        if face.confidence is not None and face.confidence < CLEAN_TRANSCRIPT_MIN_CONF:
            return False
    return True


def build_structure_request(
    transcript: Transcript,
    faces: Sequence[PreparedFace],
    settings: Settings,
    *,
    attach_images: Optional[bool] = None,
    target_recipe_label: Optional[str] = None,
) -> tuple[LLMRequest, PromptRecord]:
    """Builds the LLMRequest and PromptRecord for Stage 5 recipe structuring."""
    if not transcript or not transcript.faces:
        raise ExtractionUnavailable(
            "No transcript faces provided for recipe structuring.",
            reason=FailureReason.INVALID_RESPONSE,
            retryable=False,
        )

    try:
        prompt_record: PromptRecord = get_prompt(PROMPT_STRUCTURE)
    except KeyError:
        raise ExtractionUnavailable(
            f"Structure prompt template '{PROMPT_STRUCTURE}' not found in registry.",
            reason=FailureReason.INVALID_RESPONSE,
            retryable=False,
        )

    model = settings.get_stage_model(LLMStage.STRUCTURE)
    timeout_s = settings.get_stage_timeout(LLMStage.STRUCTURE)
    transcript_text = _format_transcript_text(transcript)

    timeout_s = max(timeout_s, 60.0 + (len(transcript_text) // 500) * 15.0 + len(faces) * 15.0)
    profile_params = settings.profile_params()
    thinking_budget = profile_params.get("thinking_budget_structure")
    max_output_tokens = max(
        int(profile_params.get("max_output_tokens", 8192)),
        (int(thinking_budget) if thinking_budget is not None else 0) + 8192,
    )

    if attach_images is not None:
        should_attach_images = bool(attach_images)
    else:
        is_best_profile = (settings.quality_profile or "").lower() == "best"
        should_attach_images = is_best_profile or not _is_transcript_clean(transcript)

    prompt_header = (
        "Structure the following recipe card transcript into Recipe Schema v2. "
        "Adhere to all schema constraints: never invent quantities (missing amounts must be null), "
        "preserve verbatim original_text, set accurate source_face indices, "
        "isolate clipping and margin noise into notes, and set title_is_inferred accurately."
    )
    if target_recipe_label and target_recipe_label.strip():
        clean_label = target_recipe_label.strip()
        prompt_header += (
            f' Extract ONLY the recipe titled/labeled "{clean_label}" and ignore any adjacent recipes.'
        )

    parts: List[Union[TextPart, ImagePart]] = [
        TextPart(text=f"{prompt_header}\n\n{transcript_text}")
    ]

    if should_attach_images:
        for face in faces:
            parts.append(
                ImagePart(
                    data=face.data,
                    mime_type=face.mime_type,
                    label=face.label,
                )
            )

    meta: Dict[str, Any] = {
        "n_faces": len(faces),
        "transcript_model": transcript.model,
        "transcript_prompt_id": transcript.prompt_id,
        "images_attached": should_attach_images,
    }
    if target_recipe_label and target_recipe_label.strip():
        meta["target_recipe_label"] = target_recipe_label.strip()

    request = LLMRequest(
        stage=LLMStage.STRUCTURE,
        model=model,
        system_instruction=prompt_record.text,
        parts=parts,
        response_model=RecipeStructureResponse,
        temperature=0.0,
        thinking_budget=thinking_budget,
        max_output_tokens=max_output_tokens,
        timeout_s=timeout_s,
        metadata=meta,
    )
    return request, prompt_record


async def parse_structure_response(
    response: Optional[Any],
    transcript: Transcript,
    n_faces: int,
    llm_client: LLMClient,
    settings: Settings,
) -> Recipe:
    """Parses and post-processes an LLMResponse into a validated Recipe."""
    recipe: Optional[Recipe] = None
    if response is not None and response.parsed is not None:
        if isinstance(response.parsed, RecipeStructureResponse):
            recipe = response.parsed.to_recipe()
        elif isinstance(response.parsed, Recipe):
            recipe = response.parsed
        elif isinstance(response.parsed, dict):
            try:
                recipe = RecipeStructureResponse.model_validate(response.parsed).to_recipe()
            except Exception:
                recipe = Recipe.model_validate(response.parsed)
    elif response is not None and response.raw_text:
        try:
            from recipeboxer.extraction.repair import validate_and_repair
            repaired = await validate_and_repair(response.raw_text, llm_client, settings)
            recipe = repaired
        except Exception as parse_err:
            raise ExtractionUnavailable(
                f"Failed to parse structured recipe schema: {parse_err}",
                reason=FailureReason.SCHEMA_VALIDATION,
                details={"raw_text": response.raw_text[:500]},
            ) from parse_err

    if recipe is None:
        raise ExtractionUnavailable(
            "Structuring pass did not yield a valid Recipe model.",
            reason=FailureReason.SCHEMA_VALIDATION,
        )

    return _postprocess_recipe(recipe, transcript, n_faces)


async def structure(
    transcript: Transcript,
    faces: list[PreparedFace],
    llm_client: LLMClient,
    settings: Settings,
    *,
    attach_images: Optional[bool] = None,
    target_recipe_label: Optional[str] = None,
) -> Recipe:
    """Structures recipe transcript and card faces into Recipe Schema v2."""
    request, _prompt_record = build_structure_request(
        transcript=transcript,
        faces=faces,
        settings=settings,
        attach_images=attach_images,
        target_recipe_label=target_recipe_label,
    )

    response: Optional[Any] = None
    try:
        from recipeboxer.extraction.repair import generate_with_empty_retry

        response = await generate_with_empty_retry(llm_client, request)
    except BudgetExceeded:
        raise
    except StageUnavailableError as exc:
        raw_text_payload = exc.details.get("raw_text") if exc.details else None
        if raw_text_payload and exc.reason in (FailureReason.INVALID_RESPONSE, FailureReason.SCHEMA_VALIDATION):
            try:
                from recipeboxer.extraction.repair import validate_and_repair
                logger.info("Attempting repair loop on invalid structure response: %s", exc)
                repaired = await validate_and_repair(raw_text_payload, llm_client, settings)
                return _postprocess_recipe(repaired, transcript, len(faces))
            except Exception as repair_exc:
                logger.warning("Repair loop failed after parse error: %s", repair_exc)
        if isinstance(exc, ExtractionUnavailable):
            raise
        raise ExtractionUnavailable(
            str(exc),
            reason=exc.reason,
            card_ids=exc.card_ids,
            retryable=exc.retryable,
            details=exc.details,
        ) from exc
    except Exception as exc:
        reason = (
            FailureReason.TIMEOUT
            if isinstance(exc, (asyncio.TimeoutError, TimeoutError))
            or "timeout" in str(exc).lower()
            else FailureReason.MODEL_UNAVAILABLE
        )
        raise ExtractionUnavailable(
            f"Structuring call failed: {exc}",
            reason=reason,
            details={"error": str(exc)},
        ) from exc

    return await parse_structure_response(response, transcript, len(faces), llm_client, settings)


__all__ = [
    "CLEAN_TRANSCRIPT_MIN_CONF",
    "build_structure_request",
    "parse_structure_response",
    "structure",
    "PROMPT_STRUCTURE",
]
