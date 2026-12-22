"""Multimodal Gemini visual fingerprint extractor for RecipeBoxer.

Analyzes physical recipe card scans to extract paper colorimetry, ruling patterns,
ink medium, physical stains/artifacts, boundary text, and functional card role.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import io
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageFilter, ImageOps
from pydantic import BaseModel, Field, model_validator

from recipeboxer.ai.client import ImagePart, LLMClient, LLMRequest, LLMStage, TextPart, create_llm_client
from recipeboxer.config import get_settings
from recipeboxer.ingestion.scanner import ScannedCard
from recipeboxer.models.domain import (
    ArtifactType,
    BoundaryText,
    CardQuadrant,
    CardRegion,
    CardRole,
    InkColor,
    InkInfo,
    InkType,
    PaperColorInfo,
    PaperColorTone,
    PaperRulingInfo,
    PaperRulingType,
    PhysicalArtifact,
    VisualFingerprint,
)
from recipeboxer.models.failures import (
    BudgetExceeded,
    FailureReason,
    FingerprintUnavailable,
    StageUnavailableError,
)
from recipeboxer.models.features import CaptureMeta
from recipeboxer.prompts import get_prompt
from recipeboxer.storage.cache import FingerprintCache
from recipeboxer.vision.heuristics import hex_to_lab, rgb_to_lab
from recipeboxer.vision.preprocessing import (
    extract_paper_color_palette,
    normalize_exif_orientation_bytes,
)

logger = logging.getLogger(__name__)

# System instruction loaded dynamically from registry
FINGERPRINT_SYSTEM_INSTRUCTION = get_prompt("fingerprint_v2").text


class ProposedRegionResponse(BaseModel):
    """Gemini-schema-compatible proposed sub-region for multi-recipe card faces."""

    region_id: str = Field(default="", description="Region identifier")
    parent_card_id: Optional[str] = Field(default=None, description="Optional parent card identifier")
    bbox: Optional[List[float]] = Field(
        default=None,
        description="Normalized [ymin, xmin, ymax, xmax] bounding box in [0.0, 1.0]",
    )
    label: Optional[str] = Field(default=None, description="Optional region label or recipe title")
    role: Optional[str] = Field(default=None, description="Optional region role")

    @model_validator(mode="before")
    @classmethod
    def _coerce_card_region(cls, data: Any) -> Any:
        if isinstance(data, CardRegion):
            return data.model_dump()
        if isinstance(data, dict) and isinstance(data.get("bbox"), tuple):
            copied = dict(data)
            copied["bbox"] = list(copied["bbox"])
            return copied
        return data


class FingerprintV2Response(BaseModel):
    """Structured Pydantic response model for Gemini multimodal fingerprinting (WP-G1).

    Maintains a flat, Gemini-schema-friendly structure with primitive types and enums.
    """

    visible_title: Optional[str] = Field(
        default=None,
        description="Visible recipe title exactly as printed/written, or null if absent",
    )
    first_lines: List[str] = Field(
        default_factory=list,
        description="First 1-2 transcribed lines exactly as printed",
    )
    last_lines: List[str] = Field(
        default_factory=list,
        description="Last 1-2 transcribed lines exactly as printed",
    )
    printed_markers: List[str] = Field(
        default_factory=list,
        description="Explicit printed page, part, or sequence markers (e.g. '2', 'cont\\'d', 'over')",
    )
    text_cut_off_start: Optional[bool] = Field(
        default=None,
        description="Whether text begins abruptly mid-sentence/direction",
    )
    text_cut_off_end: Optional[bool] = Field(
        default=None,
        description="Whether text ends abruptly without terminal punctuation",
    )
    sections_detected: List[str] = Field(
        default_factory=list,
        description="Detected recipe sections, e.g. ['ingredients', 'directions', 'notes']",
    )
    script_descriptor: Optional[str] = Field(
        default=None,
        description="Factual description of handwriting or typography",
    )
    orientation_deg: Optional[int] = Field(
        default=0,
        description="Estimated upright rotation angle (0, 90, 180, 270)",
    )
    looks_like_back: Optional[bool] = Field(
        default=None,
        description="Whether card face appears to be the back of a recipe card",
    )
    has_ingredients: Optional[bool] = Field(
        default=None,
        description="Whether ingredient lines are present",
    )
    has_directions: Optional[bool] = Field(
        default=None,
        description="Whether directions/steps are present",
    )
    role: CardRole = Field(
        default=CardRole.UNKNOWN,
        description="Classified functional card role",
    )
    role_confidence: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Confidence in role classification",
    )
    paper_tone: PaperColorTone = Field(
        default=PaperColorTone.WHITE,
        description="Categorical substrate color tone",
    )
    paper_color_hex: Optional[str] = Field(
        default="#FFFFFF",
        description="Approximate hex color of paper substrate",
    )
    paper_ruling: PaperRulingType = Field(
        default=PaperRulingType.NONE,
        description="Ruling line or grid category",
    )
    ink_color: InkColor = Field(
        default=InkColor.UNKNOWN,
        description="Dominant ink color",
    )
    ink_type: InkType = Field(
        default=InkType.UNKNOWN,
        description="Writing instrument or printing medium",
    )
    stains_or_damage: List[str] = Field(
        default_factory=list,
        description="Physical artifacts, stains, or damage observed",
    )
    content_category: Optional[str] = Field(
        default=None,
        description="Content category: recipe | continuation_or_note | blank | advertisement | personal_non_recipe | divider",
    )
    non_recipe_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence in [0.0, 1.0] that this card is non-recipe content (0.0 for recipes or continuations)",
    )
    full_transcript: Optional[str] = Field(
        default=None,
        description="Complete verbatim text transcribed from the card face (marking unreadable spans '[illegible]')",
    )
    illegible_spans: List[str] = Field(
        default_factory=list,
        description="Unreadable, faded, torn, or obscured text spans observed on the card face",
    )
    margin_notes: List[str] = Field(
        default_factory=list,
        description="Handwritten margin notes, dates, attributions, or side annotations",
    )
    ocr_confidence: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Overall transcription legibility and OCR confidence in [0.0, 1.0]",
    )
    contains_multiple_recipes: bool = Field(
        default=False,
        description="True when the card/page visibly contains two or more distinct recipes",
    )
    recipe_count_estimate: int = Field(
        default=1,
        ge=1,
        description="Estimated count of distinct recipes visible on this card face",
    )
    visible_titles: List[str] = Field(
        default_factory=list,
        description="List of distinct recipe titles visible on this card face",
    )
    proposed_regions: List[ProposedRegionResponse] = Field(
        default_factory=list,
        description="Optional proposed sub-regions when multiple recipes appear on one face",
    )


def _coerce_proposed_regions(raw_regions: Any, card_id: str) -> List[CardRegion]:
    """Maps raw region dicts or response objects to CardRegion models."""
    regions: List[CardRegion] = []
    if not raw_regions:
        return regions
    for idx, item in enumerate(raw_regions):
        if isinstance(item, CardRegion):
            regions.append(item.model_copy(update={"parent_card_id": item.parent_card_id or card_id}))
            continue
        item_dict = item.model_dump() if hasattr(item, "model_dump") else item
        if not isinstance(item_dict, dict):
            continue
        raw_bbox = item_dict.get("bbox")
        bbox_tuple: Optional[Tuple[float, float, float, float]] = None
        if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
            try:
                bbox_tuple = (
                    float(raw_bbox[0]),
                    float(raw_bbox[1]),
                    float(raw_bbox[2]),
                    float(raw_bbox[3]),
                )
            except (TypeError, ValueError):
                bbox_tuple = None
        region_id = str(item_dict.get("region_id") or f"{card_id}_reg_{idx + 1}")
        parent_card_id = str(item_dict.get("parent_card_id") or card_id)
        regions.append(
            CardRegion(
                region_id=region_id,
                parent_card_id=parent_card_id,
                bbox=bbox_tuple,
                label=item_dict.get("label"),
                role=item_dict.get("role"),
            )
        )
    return regions


def compute_fingerprint_cache_key(image_sha256: str, model: str, prompt_version: str) -> str:
    """Computes deterministic cache key from image hash, stage model, and prompt version."""
    raw = f"{image_sha256.lower().strip()}:{model.strip()}:{prompt_version.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _map_payload_to_fingerprint(
    payload: Any,
    card_id: str,
    image_path: str,
    sha256_hash: str,
) -> VisualFingerprint:
    """Maps structured response model, VisualFingerprint, or dict to VisualFingerprint with §1.3 fields."""
    if isinstance(payload, VisualFingerprint):
        fp = payload.model_copy()
        fp.card_id = card_id
        fp.image_path = image_path
        if sha256_hash and not fp.sha256_hash:
            fp.sha256_hash = sha256_hash
        fp.degraded = False
        fp.degraded_reason = None
        if not fp.first_lines and fp.boundary_text and fp.boundary_text.first_line:
            fp.first_lines = [fp.boundary_text.first_line]
        if not fp.last_lines and fp.boundary_text and fp.boundary_text.last_line:
            fp.last_lines = [fp.boundary_text.last_line]
        if fp.first_lines and (not fp.boundary_text or not fp.boundary_text.first_line):
            fp.boundary_text.first_line = fp.first_lines[0]
        if fp.last_lines and (not fp.boundary_text or not fp.boundary_text.last_line):
            fp.boundary_text.last_line = fp.last_lines[-1]
        return fp

    data = payload
    if hasattr(payload, "model_dump"):
        data = payload.model_dump()
    elif not isinstance(data, dict):
        raise TypeError(f"Cannot map payload of type {type(payload)} to VisualFingerprint")

    # If payload is already a full serialized VisualFingerprint
    if "paper_color" in data and isinstance(data["paper_color"], (PaperColorInfo, dict)):
        data["card_id"] = card_id
        data["image_path"] = image_path
        data["sha256_hash"] = sha256_hash or data.get("sha256_hash", "")
        data["degraded"] = False
        data["degraded_reason"] = None
        fp = VisualFingerprint.model_validate(data)
        if not fp.first_lines and fp.boundary_text and fp.boundary_text.first_line:
            fp.first_lines = [fp.boundary_text.first_line]
        if not fp.last_lines and fp.boundary_text and fp.boundary_text.last_line:
            fp.last_lines = [fp.boundary_text.last_line]
        return fp

    # Mapping from FingerprintV2Response
    role_val = data.get("role", CardRole.UNKNOWN)
    role_conf = float(data.get("role_confidence", 0.8))

    paper_tone = data.get("paper_tone", PaperColorTone.WHITE)
    paper_tone_str = paper_tone.value if isinstance(paper_tone, PaperColorTone) else str(paper_tone)
    paper_color_hex = data.get("paper_color_hex") or "#FFFFFF"
    lab_l, lab_a, lab_b = hex_to_lab(paper_color_hex)
    paper_color_info = PaperColorInfo(
        tone_name=paper_tone_str,
        hex_approx=paper_color_hex,
        lab_l=round(lab_l, 4),
        lab_a=round(lab_a, 4),
        lab_b=round(lab_b, 4),
        tone_enum=paper_tone if isinstance(paper_tone, PaperColorTone) else None,
    )

    ruling_val = data.get("paper_ruling", PaperRulingType.NONE)
    ruling_type = ruling_val if isinstance(ruling_val, PaperRulingType) else PaperRulingType.NONE
    has_ruling = ruling_type not in (PaperRulingType.NONE, PaperRulingType.UNRULED_BLANK)
    ruling_info = PaperRulingInfo(
        has_ruling=has_ruling,
        ruling_type=ruling_type,
    )

    ink_color_val = data.get("ink_color", InkColor.UNKNOWN)
    ink_color = ink_color_val if isinstance(ink_color_val, InkColor) else InkColor.UNKNOWN
    ink_type_val = data.get("ink_type", InkType.UNKNOWN)
    ink_type = ink_type_val if isinstance(ink_type_val, InkType) else InkType.UNKNOWN
    ink_info = InkInfo(ink_color=ink_color, ink_type=ink_type)

    artifacts: List[PhysicalArtifact] = []
    for art_raw in data.get("stains_or_damage", []):
        art_str = str(art_raw).strip().upper().replace(" ", "_")
        try:
            art_type = ArtifactType(art_str)
        except ValueError:
            art_type = ArtifactType.SMUDGE
        artifacts.append(PhysicalArtifact(artifact_type=art_type, quadrant=CardQuadrant.CENTER))

    first_lines = list(data.get("first_lines") or [])
    last_lines = list(data.get("last_lines") or [])
    printed_markers = list(data.get("printed_markers") or [])
    text_cut_off_start = data.get("text_cut_off_start")
    text_cut_off_end = data.get("text_cut_off_end")

    first_line_str = first_lines[0] if first_lines else ""
    last_line_str = last_lines[-1] if last_lines else ""
    boundary_text = BoundaryText(
        first_line=first_line_str,
        last_line=last_line_str,
        has_continuation_symbol=bool(printed_markers or text_cut_off_end),
        is_cut_off_mid_sentence=bool(text_cut_off_end),
    )

    raw_cat = data.get("content_category")
    content_category = str(raw_cat).strip().lower() if raw_cat is not None and str(raw_cat).strip() else None
    raw_nrc = data.get("non_recipe_confidence")
    non_recipe_confidence = max(0.0, min(1.0, float(raw_nrc))) if raw_nrc is not None else 0.0

    raw_ft = data.get("full_transcript")
    full_transcript = raw_ft if isinstance(raw_ft, str) and raw_ft.strip() else None
    _span_placeholders = frozenset({"none", "n/a", "nil", "null", "-"})
    illegible_spans = [
        s.strip()
        for raw_s in (data.get("illegible_spans") or [])
        for s in (str(raw_s),)
        if s.strip() and s.strip().lower() not in _span_placeholders
    ]
    margin_notes = [str(s).strip() for s in (data.get("margin_notes") or []) if str(s).strip()]
    raw_ocr_conf = data.get("ocr_confidence")
    ocr_confidence = max(0.0, min(1.0, float(raw_ocr_conf))) if raw_ocr_conf is not None else None

    contains_multiple_recipes = bool(data.get("contains_multiple_recipes", False))
    raw_rce = data.get("recipe_count_estimate")
    recipe_count_estimate = max(1, int(raw_rce)) if raw_rce is not None else 1
    visible_titles = [str(t).strip() for t in (data.get("visible_titles") or []) if str(t).strip()]
    proposed_regions = _coerce_proposed_regions(data.get("proposed_regions"), card_id)

    return VisualFingerprint(
        card_id=card_id,
        image_path=image_path,
        sha256_hash=sha256_hash,
        role=role_val,
        role_confidence=role_conf,
        paper_color=paper_color_info,
        ruling=ruling_info,
        ink=ink_info,
        artifacts=artifacts,
        boundary_text=boundary_text,
        extracted_at=datetime.now(timezone.utc),
        degraded=False,
        degraded_reason=None,
        visible_title=data.get("visible_title"),
        first_lines=first_lines,
        last_lines=last_lines,
        printed_markers=printed_markers,
        text_cut_off_end=text_cut_off_end,
        text_cut_off_start=text_cut_off_start,
        sections_detected=list(data.get("sections_detected") or []),
        script_descriptor=data.get("script_descriptor"),
        orientation_deg=data.get("orientation_deg", 0),
        looks_like_back=data.get("looks_like_back"),
        has_ingredients=data.get("has_ingredients"),
        has_directions=data.get("has_directions"),
        content_category=content_category,
        non_recipe_confidence=non_recipe_confidence,
        full_transcript=full_transcript,
        illegible_spans=illegible_spans,
        margin_notes=margin_notes,
        ocr_confidence=ocr_confidence,
        contains_multiple_recipes=contains_multiple_recipes,
        recipe_count_estimate=recipe_count_estimate,
        visible_titles=visible_titles,
        proposed_regions=proposed_regions,
    )



class GeminiVisualExtractor:
    """Multimodal visual fingerprint extractor using Gemini vision models."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        client: Optional[Any] = None,
        llm_client: Optional[LLMClient] = None,
        cache: Optional[FingerprintCache] = None,
    ) -> None:
        """Initialize GeminiVisualExtractor.

        Args:
            api_key: Optional Gemini API key. Defaults to settings.
            model_name: Optional model override. Defaults to settings.get_stage_model(LLMStage.FINGERPRINT).
            client: Optional mock or custom Gemini client for testing.
            llm_client: Optional production-hardened LLMClient instance.
            cache: Optional persistent FingerprintCache instance.
        """
        self.settings = get_settings()
        self.api_key = api_key or self.settings.gemini_api_key
        self.model_name = model_name or self.settings.get_stage_model(LLMStage.FINGERPRINT)
        self.llm_client = llm_client
        if self.llm_client is None and isinstance(client, LLMClient):
            self.llm_client = client
        self.cache = cache

    def compute_cache_key(self, image_sha256: str) -> str:
        """Computes deterministic cache key from image hash, stage model, and prompt version."""
        prompt_record = get_prompt("fingerprint_v2")
        model = self.settings.get_stage_model(LLMStage.FINGERPRINT)
        return compute_fingerprint_cache_key(image_sha256, model, prompt_record.version)

    def get_cached_fingerprint(
        self,
        image_sha256: str,
        image_path: Optional[str] = None,
    ) -> Optional[VisualFingerprint]:
        """Retrieves a cached fingerprint by compound cache key."""
        if self.cache is None:
            return None
        cache_key = self.compute_cache_key(image_sha256)
        fp = self.cache.get(cache_key, image_path=image_path)
        if fp is not None:
            fp.sha256_hash = image_sha256
        return fp

    @staticmethod
    def _extract_capture_meta(card_input: Any) -> Optional[CaptureMeta]:
        """Extracts a defensive copy of CaptureMeta from a ScannedCard-like input if present."""
        meta = getattr(card_input, "capture_meta", None)
        if meta is None:
            meta = getattr(card_input, "capture", None)
        if isinstance(meta, CaptureMeta):
            return meta.model_copy()
        if meta is not None and hasattr(meta, "model_dump"):
            try:
                return CaptureMeta.model_validate(meta.model_dump())
            except Exception:
                return None
        return None

    @staticmethod
    def _attach_capture_meta(fp: VisualFingerprint, capture_meta: Optional[CaptureMeta]) -> VisualFingerprint:
        """Attaches current scan's CaptureMeta onto a VisualFingerprint without mutating cache keys."""
        if capture_meta is not None:
            fp.capture = capture_meta.model_copy()
        return fp

    def put_cached_fingerprint(self, fp: VisualFingerprint) -> None:
        """Persists a fingerprint in FingerprintCache keyed by compound cache key."""
        if self.cache is None:
            return
        cache_key = self.compute_cache_key(fp.sha256_hash)
        # Strip transient per-run capture_meta from cached entry; live scan attaches current capture_meta on hit
        fp_to_cache = fp.model_copy(update={"sha256_hash": cache_key, "capture": None})
        self.cache.put(fp_to_cache)

    async def __call__(self, card_input: Union[ScannedCard, Path, str, bytes, Image.Image]) -> VisualFingerprint:
        """Async callable interface for IngestionRunner compatibility."""
        return await self.extract(card_input)

    async def extract(
        self,
        card_input: Union[ScannedCard, Path, str, bytes, Image.Image],
        sha256_hash: Optional[str] = None,
        card_id: Optional[str] = None,
    ) -> VisualFingerprint:
        """Extracts a VisualFingerprint from a scanned card input asynchronously.

        Args:
            card_input: ScannedCard, Path, string path, raw bytes, or PIL Image.
            sha256_hash: Optional pre-calculated SHA-256 hash.
            card_id: Optional card identifier.

        Returns:
            VisualFingerprint object.
        """
        # Resolve image bytes, path, ID, and optional capture_meta (sha256_hash stays on raw original bytes)
        image_bytes, image_path_str, resolved_id, resolved_hash = self._resolve_card_input(
            card_input, sha256_hash, card_id
        )
        capture_meta = self._extract_capture_meta(card_input)

        # 0. Check cache if available
        if self.cache is not None:
            cached_fp = self.get_cached_fingerprint(resolved_hash, image_path=image_path_str)
            if cached_fp is not None:
                cached_fp.card_id = resolved_id
                cached_fp.image_path = image_path_str
                cached_fp.sha256_hash = resolved_hash
                return self._attach_capture_meta(cached_fp, capture_meta)

        # 1. Single path: injected llm_client or create_llm_client(self.settings)
        active_llm = self._resolve_active_client()

        if active_llm is not None:
            fp = await self._call_llm_client_fingerprint(
                image_bytes, resolved_id, image_path_str, resolved_hash, client=active_llm
            )
            if self.cache is not None and not fp.degraded:
                self.put_cached_fingerprint(fp)
            return self._attach_capture_meta(fp, capture_meta)

        # 2. Offline degraded fallback per WP-G1 contract (no client available)
        fp = self._extract_offline_fingerprint(
            image_bytes,
            resolved_id,
            image_path_str,
            resolved_hash,
            degraded=True,
            degraded_reason="Offline pixel-only analysis (no API key configured)",
        )
        return self._attach_capture_meta(fp, capture_meta)

    def _resolve_active_client(self, client: Optional[LLMClient] = None) -> Optional[LLMClient]:
        """Resolves the active LLMClient from override, instance, settings, or API key."""
        active_llm = client or self.llm_client or create_llm_client(self.settings)
        if active_llm is None and self.api_key and not self.api_key.startswith("mock"):
            try:
                from recipeboxer.ai.client import GenAIClient
                active_llm = GenAIClient(api_key=self.api_key, settings=self.settings)
            except Exception:
                active_llm = None
        return active_llm

    def _build_fingerprint_request(self, image_bytes: bytes) -> LLMRequest:
        """Constructs an LLMRequest for Stage 2 visual fingerprinting."""
        prompt_record = get_prompt("fingerprint_v2")
        model = self.settings.get_stage_model(LLMStage.FINGERPRINT)
        thinking_budget = self.settings.profile_params().get("thinking_budget_fingerprint")
        max_output_tokens = max(4096, (int(thinking_budget) if thinking_budget is not None else 0) + 4096)
        parts: List[Union[TextPart, ImagePart]] = [
            TextPart(text="Analyze the provided recipe card image and extract a complete visual fingerprint."),
        ]
        if image_bytes:
            oriented_bytes = normalize_exif_orientation_bytes(image_bytes, jpeg_quality=92)
            parts.append(ImagePart(data=oriented_bytes, label="recipe_card_image"))
        return LLMRequest(
            stage=LLMStage.FINGERPRINT,
            model=model,
            system_instruction=prompt_record.text,
            parts=parts,
            response_model=FingerprintV2Response,
            temperature=0.0,
            thinking_budget=thinking_budget,
            max_output_tokens=max_output_tokens,
        )

    @staticmethod
    def _raise_mapped_fingerprint_error(exc: Exception, card_ids: List[str]) -> None:
        """Maps client/transport exceptions to typed FingerprintUnavailable or re-raises BudgetExceeded."""
        if isinstance(exc, (FingerprintUnavailable, BudgetExceeded)):
            raise exc
        if isinstance(exc, StageUnavailableError):
            raise FingerprintUnavailable(
                str(exc),
                reason=getattr(exc, "reason", FailureReason.MODEL_UNAVAILABLE),
                card_ids=card_ids,
                retryable=getattr(exc, "retryable", True),
                details=getattr(exc, "details", {}),
            ) from exc
        reason = FailureReason.MODEL_UNAVAILABLE
        err_msg = str(exc).lower()
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in err_msg or "timed out" in err_msg or "deadline" in err_msg:
            reason = FailureReason.TIMEOUT
        elif "rate" in err_msg or "quota" in err_msg or "429" in err_msg:
            reason = FailureReason.RATE_LIMITED
        elif "schema" in err_msg or "validation" in err_msg:
            reason = FailureReason.SCHEMA_VALIDATION
        elif "invalid" in err_msg or "json" in err_msg:
            reason = FailureReason.INVALID_RESPONSE
        raise FingerprintUnavailable(
            f"Gemini LLMClient fingerprint call failed: {exc}",
            reason=reason,
            card_ids=card_ids,
        ) from exc

    @staticmethod
    def _parse_fingerprint_response(
        resp: Any,
        card_id: str,
        image_path: str,
        sha256_hash: str,
    ) -> VisualFingerprint:
        """Parses an LLMResponse into a VisualFingerprint."""
        if getattr(resp, "parsed", None) is None and getattr(resp, "raw_text", None):
            try:
                from recipeboxer.ai.client import _extract_json_text
                cleaned = _extract_json_text(resp.raw_text)
                parsed_data = json.loads(cleaned)
                return _map_payload_to_fingerprint(parsed_data, card_id, image_path, sha256_hash)
            except Exception as exc:
                raise FingerprintUnavailable(
                    f"Failed to parse fingerprint JSON from LLMClient: {exc}",
                    reason=FailureReason.INVALID_RESPONSE,
                    card_ids=[card_id],
                ) from exc
        if getattr(resp, "parsed", None) is not None:
            return _map_payload_to_fingerprint(resp.parsed, card_id, image_path, sha256_hash)
        raise FingerprintUnavailable(
            "Model returned no fingerprint payload",
            reason=FailureReason.INVALID_RESPONSE,
            card_ids=[card_id],
        )

    def _get_from_cache(
        self,
        cache: Optional[FingerprintCache],
        image_sha256: str,
        image_path: str,
        card_id: str,
    ) -> Optional[VisualFingerprint]:
        if cache is None:
            return None
        cache_key = self.compute_cache_key(image_sha256)
        fp = cache.get(cache_key, image_path=image_path)
        if fp is not None:
            fp.card_id = card_id
            fp.image_path = image_path
            fp.sha256_hash = image_sha256
        return fp

    def _put_to_cache(self, cache: Optional[FingerprintCache], fp: VisualFingerprint) -> None:
        if cache is None or fp.degraded:
            return
        cache_key = self.compute_cache_key(fp.sha256_hash)
        cache.put(fp.model_copy(update={"sha256_hash": cache_key, "capture": None}))

    async def extract_batch(
        self,
        cards: Sequence[Union[ScannedCard, Path, str, bytes, Image.Image]],
        *,
        cache: Optional[FingerprintCache] = None,
        llm_client: Optional[LLMClient] = None,
    ) -> List[VisualFingerprint]:
        """Extracts VisualFingerprints for a sequence of cards, using Batch API when enabled.

        Checks FingerprintCache first, submits all uncached cards via ``generate_batch()``
        when ``getattr(active_client, "use_batch_api", False)`` is True, and falls back
        to the per-card ``extract()`` path otherwise.
        """
        if not cards:
            return []

        eff_cache = cache if cache is not None else self.cache
        active_llm = self._resolve_active_client(client=llm_client)

        if getattr(active_llm, "use_batch_api", False) is not True:
            # Preserve existing per-card path when batch API is disabled
            if cache is None and llm_client is None:
                return [await self.extract(card) for card in cards]
            out: List[VisualFingerprint] = []
            for card in cards:
                image_bytes, image_path_str, resolved_id, resolved_hash = self._resolve_card_input(card)
                capture_meta = self._extract_capture_meta(card)
                cached_fp = self._get_from_cache(eff_cache, resolved_hash, image_path_str, resolved_id)
                if cached_fp is not None:
                    out.append(self._attach_capture_meta(cached_fp, capture_meta))
                    continue
                if active_llm is not None:
                    fp = await self._call_llm_client_fingerprint(
                        image_bytes, resolved_id, image_path_str, resolved_hash, client=active_llm
                    )
                    self._put_to_cache(eff_cache, fp)
                else:
                    fp = self._extract_offline_fingerprint(
                        image_bytes,
                        resolved_id,
                        image_path_str,
                        resolved_hash,
                        degraded=True,
                        degraded_reason="Offline pixel-only analysis (no API key configured)",
                    )
                out.append(self._attach_capture_meta(fp, capture_meta))
            return out

        results: List[Optional[VisualFingerprint]] = [None] * len(cards)
        uncached: List[Tuple[int, bytes, str, str, str, Optional[CaptureMeta]]] = []
        for idx, card in enumerate(cards):
            image_bytes, image_path_str, resolved_id, resolved_hash = self._resolve_card_input(card)
            capture_meta = self._extract_capture_meta(card)
            cached_fp = self._get_from_cache(eff_cache, resolved_hash, image_path_str, resolved_id)
            if cached_fp is not None:
                results[idx] = self._attach_capture_meta(cached_fp, capture_meta)
            else:
                uncached.append((idx, image_bytes, image_path_str, resolved_id, resolved_hash, capture_meta))

        if not uncached:
            return [fp for fp in results if fp is not None]

        reqs = [self._build_fingerprint_request(item[1]) for item in uncached]
        card_ids = [item[3] for item in uncached]
        try:
            resps = await active_llm.generate_batch(reqs)  # type: ignore[union-attr]
        except Exception as exc:
            self._raise_mapped_fingerprint_error(exc, card_ids)

        if len(resps) != len(uncached):
            raise FingerprintUnavailable(
                f"Batch fingerprint response count mismatch: expected {len(uncached)}, got {len(resps)}",
                reason=FailureReason.INVALID_RESPONSE,
                card_ids=card_ids,
            )

        for (idx, _img_bytes, image_path_str, resolved_id, resolved_hash, capture_meta), resp in zip(uncached, resps):
            fp = self._parse_fingerprint_response(resp, resolved_id, image_path_str, resolved_hash)
            self._put_to_cache(eff_cache, fp)
            results[idx] = self._attach_capture_meta(fp, capture_meta)

        return [fp for fp in results if fp is not None]

    def extract_sync(
        self,
        card_input: Union[ScannedCard, Path, str, bytes, Image.Image],
        sha256_hash: Optional[str] = None,
        card_id: Optional[str] = None,
    ) -> VisualFingerprint:
        """Synchronous extraction method."""
        image_bytes, image_path_str, resolved_id, resolved_hash = self._resolve_card_input(
            card_input, sha256_hash, card_id
        )
        capture_meta = self._extract_capture_meta(card_input)
        fp = self._extract_offline_fingerprint(
            image_bytes,
            resolved_id,
            image_path_str,
            resolved_hash,
            degraded=True,
            degraded_reason="Synchronous offline pixel-only extraction",
        )
        return self._attach_capture_meta(fp, capture_meta)

    def _resolve_card_input(
        self,
        card_input: Union[ScannedCard, Path, str, bytes, Image.Image],
        sha256_hash: Optional[str] = None,
        card_id: Optional[str] = None,
    ) -> Tuple[bytes, str, str, str]:
        """Normalizes diverse card input types into (bytes, path_str, card_id, sha256_hash)."""
        if isinstance(card_input, ScannedCard) or hasattr(card_input, "file_path"):
            fp_path = Path(card_input.file_path)
            raw_bytes = fp_path.read_bytes() if fp_path.exists() else b""
            c_hash = getattr(card_input, "sha256_hash", None) or hashlib.sha256(raw_bytes).hexdigest()
            c_id = getattr(card_input, "card_id", fp_path.name)
            return (raw_bytes, str(fp_path), c_id, c_hash)

        if isinstance(card_input, (Path, str)):
            p = Path(card_input)
            raw_bytes = p.read_bytes() if p.exists() else b""
            c_hash = sha256_hash or hashlib.sha256(raw_bytes).hexdigest()
            c_id = card_id or p.name
            return (raw_bytes, str(p), c_id, c_hash)

        if isinstance(card_input, bytes):
            c_hash = sha256_hash or hashlib.sha256(card_input).hexdigest()
            c_id = card_id or f"card_{c_hash[:8]}"
            return (card_input, f"/memory/{c_id}.jpg", c_id, c_hash)

        if isinstance(card_input, Image.Image):
            buf = io.BytesIO()
            card_input.save(buf, format="JPEG")
            raw_bytes = buf.getvalue()
            c_hash = sha256_hash or hashlib.sha256(raw_bytes).hexdigest()
            c_id = card_id or f"card_{c_hash[:8]}"
            return (raw_bytes, f"/memory/{c_id}.jpg", c_id, c_hash)

        raise TypeError(f"Unsupported card input type: {type(card_input)}")

    async def _call_llm_client_fingerprint(
        self,
        image_bytes: bytes,
        card_id: str,
        image_path: str,
        sha256_hash: str,
        client: Optional[LLMClient] = None,
    ) -> VisualFingerprint:
        """Invokes LLMClient with production prompt construction and structured response model."""
        active_client = client or self.llm_client
        if active_client is None:
            raise FingerprintUnavailable(
                "No LLMClient available for fingerprinting",
                reason=FailureReason.MODEL_UNAVAILABLE,
                card_ids=[card_id],
            )

        req = self._build_fingerprint_request(image_bytes)
        resp: Any = None
        try:
            resp = await active_client.generate(req)
        except Exception as exc:
            self._raise_mapped_fingerprint_error(exc, [card_id])

        return self._parse_fingerprint_response(resp, card_id, image_path, sha256_hash)



    def _extract_offline_fingerprint(
        self,
        image_bytes: bytes,
        card_id: str,
        image_path: str,
        sha256_hash: str,
        degraded: bool = True,
        degraded_reason: Optional[str] = "Offline pixel-only analysis",
    ) -> VisualFingerprint:
        """Extracts visual properties offline purely from pixel analysis with no filename heuristics."""
        # Check for corrupt bytes
        if len(image_bytes) == 0 or b"CORRUPT" in image_bytes:
            raise ValueError(f"Corrupted or empty image data for {card_id}")

        # Decode image with Pillow (applying EXIF orientation so offline analysis sees upright pixels)
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                img_rgb = ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            raise ValueError(f"Cannot decode image data for {card_id}: {exc}")

        # 1. Paper substrate color palette via CIELAB clustering
        palette = extract_paper_color_palette(img_rgb)
        paper_centroid = palette.get("paper_centroid") or {}
        hex_color = paper_centroid.get("hex", "#FFFFFF")
        lab = paper_centroid.get("lab", (100.0, 0.0, 0.0))
        lab_l, lab_a, lab_b = lab
        tone_name = paper_centroid.get("tone_name", "White")

        # Standardize tone enum
        tone_enum: PaperColorTone
        if tone_name == "White" or (lab_l > 95.0 and abs(lab_a) < 5 and abs(lab_b) < 10):
            tone_enum = PaperColorTone.WHITE
            tone_name = "White"
        elif tone_name == "Kraft Brown" or lab_b > 25.0:
            tone_enum = PaperColorTone.KRAFT_BROWN
            tone_name = "Kraft Brown"
        elif tone_name == "Aged Cream" or lab_b > 12.0:
            tone_enum = PaperColorTone.OFF_WHITE_CREAM
            tone_name = "Aged Cream"
        elif tone_name == "Yellowed Aged":
            tone_enum = PaperColorTone.YELLOWED_AGED
            tone_name = "Yellowed Aged"
        else:
            tone_enum = PaperColorTone.OFF_WHITE_CREAM
            tone_name = tone_name or "Cream"

        paper_color_info = PaperColorInfo(
            tone_name=tone_name,
            hex_approx=hex_color,
            lab_l=round(lab_l, 4),
            lab_a=round(lab_a, 4),
            lab_b=round(lab_b, 4),
            tone_enum=tone_enum,
        )

        # 2. Ruling detection via horizontal projection profile of edge map
        w, h = img_rgb.size
        gray = img_rgb.convert("L")
        scale = min(1.0, 400.0 / max(w, h))
        sw = max(50, int(w * scale))
        sh = max(50, int(h * scale))
        small_gray = gray.resize((sw, sh), Image.BILINEAR)

        edges = small_gray.filter(ImageFilter.FIND_EDGES)
        raw_edges = edges.tobytes()
        row_edge_sums = [sum(raw_edges[y * sw : (y + 1) * sw]) for y in range(sh)]
        mean_edge = sum(row_edge_sums) / float(sh) if sh else 1.0

        peaks = [
            i
            for i in range(1, sh - 1)
            if row_edge_sums[i] > 1.4 * mean_edge
            and row_edge_sums[i] > row_edge_sums[i - 1]
            and row_edge_sums[i] > row_edge_sums[i + 1]
        ]

        has_ruling = False
        ruling_type = PaperRulingType.UNRULED_BLANK
        line_spacing_px: Optional[float] = None
        if len(peaks) >= 5:
            spacings = [peaks[i + 1] - peaks[i] for i in range(len(peaks) - 1)]
            valid_spacings = [s for s in spacings if 4 <= s <= 60]
            if len(valid_spacings) >= 3:
                median_sp = sorted(valid_spacings)[len(valid_spacings) // 2]
                regular = sum(1 for s in valid_spacings if abs(s - median_sp) <= max(2, median_sp * 0.25))
                if regular >= 3:
                    has_ruling = True
                    ruling_type = PaperRulingType.STANDARD_RULED_BLUE
                    line_spacing_px = round(median_sp / scale, 1)

        ruling_info = PaperRulingInfo(
            has_ruling=has_ruling,
            ruling_type=ruling_type,
            line_spacing_px=line_spacing_px,
        )

        # 3. Ink color from pixel clustering centroids if available
        ink_centroids = palette.get("ink_centroids", [])
        if ink_centroids:
            ink_c = ink_centroids[0]
            ink_r, ink_g, ink_b = ink_c.get("rgb", (0, 0, 0))
            i_lab_l, i_lab_a, i_lab_b = ink_c.get("lab", (0.0, 0.0, 0.0))
            if i_lab_b < -10.0 or (ink_b > ink_r + 15 and ink_b > ink_g + 15):
                ink_color = InkColor.BLUE
                ink_type = InkType.BLUE_BALLPOINT
            elif i_lab_a > 15.0 and ink_r > ink_g + 20 and ink_r > ink_b + 20:
                ink_color = InkColor.RED
                ink_type = InkType.BALLPOINT_PEN
            elif i_lab_a < -15.0 and ink_g > ink_r + 20 and ink_g > ink_b + 20:
                ink_color = InkColor.GREEN
                ink_type = InkType.BALLPOINT_PEN
            elif i_lab_l < 45.0 and abs(i_lab_a) < 15.0 and abs(i_lab_b) < 15.0:
                ink_color = InkColor.BLACK
                ink_type = InkType.BLACK_BALLPOINT
            else:
                ink_color = InkColor.UNKNOWN
                ink_type = InkType.UNKNOWN
        else:
            ink_color = InkColor.UNKNOWN
            ink_type = InkType.UNKNOWN

        ink_info = InkInfo(
            ink_color=ink_color,
            ink_type=ink_type,
        )

        # 4. Role, boundary text, and artifacts
        # In offline pixel-only mode: role=UNKNOWN, boundary_text empty, artifacts empty
        return VisualFingerprint(
            card_id=card_id,
            image_path=image_path,
            sha256_hash=sha256_hash,
            role=CardRole.UNKNOWN,
            role_confidence=0.0,
            paper_color=paper_color_info,
            ruling=ruling_info,
            ink=ink_info,
            artifacts=[],
            boundary_text=BoundaryText(
                first_line="",
                last_line="",
                has_continuation_symbol=False,
                is_cut_off_mid_sentence=False,
            ),
            extracted_at=datetime.now(timezone.utc),
            degraded=degraded,
            degraded_reason=degraded_reason,
            visible_title=None,
            first_lines=[],
            last_lines=[],
            printed_markers=[],
            text_cut_off_end=None,
            text_cut_off_start=None,
            sections_detected=[],
            script_descriptor=None,
            orientation_deg=0,
            looks_like_back=None,
            has_ingredients=None,
            has_directions=None,
            pixel=None,
            capture=None,
            embedding_ref=None,
            content_category=None,
            non_recipe_confidence=0.0,
            full_transcript=None,
            illegible_spans=[],
            margin_notes=[],
            ocr_confidence=None,
            contains_multiple_recipes=False,
            recipe_count_estimate=1,
            visible_titles=[],
            proposed_regions=[],
        )


FingerprintExtractor = GeminiVisualExtractor


async def extract_fingerprints_batch(
    cards: Sequence[Union[ScannedCard, Path, str, bytes, Image.Image]],
    *,
    extractor: Optional[GeminiVisualExtractor] = None,
    cache: Optional[FingerprintCache] = None,
    llm_client: Optional[LLMClient] = None,
) -> List[VisualFingerprint]:
    """Convenience helper invoking GeminiVisualExtractor.extract_batch."""
    active_extractor = extractor or GeminiVisualExtractor(llm_client=llm_client, cache=cache)
    return await active_extractor.extract_batch(cards, cache=cache, llm_client=llm_client)

