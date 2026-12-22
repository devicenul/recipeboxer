"""Google Antigravity SDK agent orchestrator coordinating the RecipeBoxer digitization pipeline."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from recipeboxer.agent.session import PipelineSession
from recipeboxer.config import Settings, get_settings, has_usable_gemini_key, is_usable_gemini_key
from recipeboxer.ai.client import LLMClient, LLMStage
from recipeboxer.correlation.engine import (
    FeatureToggles,
    FileImageProvider,
    GroupingEngine,
    GroupingResult,
    ImageProvider,
    _feature_is_active,
    _is_candidate_anchor,
)
from recipeboxer.correlation.background import DeckBackground
from recipeboxer.correlation.calibration import DEFAULT_CALIBRATION_PATH, LinkCalibrator
from recipeboxer.correlation.content import completeness_prior, starts_with_incoming_continuation
from recipeboxer.correlation.evidence import compute_raw_features
from recipeboxer.correlation.guards import is_likely_reject
from recipeboxer.correlation.optimizer import PairingOptimizer, path_cover
from recipeboxer.correlation.screening import top_k_candidates
from recipeboxer.correlation.semantic import GeminiSemanticVerifier, SetVerifier
from recipeboxer.exporter.plan_to_eat import PlanToEatExporter
from recipeboxer.extraction.extractor import RecipeExtractor
from recipeboxer.extraction.pipeline import ExtractionBatchItem, ExtractionPipeline
from recipeboxer.ingestion.runner import (
    IngestionConfig,
    IngestionMode,
    IngestionProgress,
    IngestionResult,
    IngestionRunner,
)
from recipeboxer.ingestion.scanner import ScannedCard, scan_card_directory
from recipeboxer.models.correlation import (
    CorrelationProposal,
    CorrelationResult,
    PairEvidence,
    SetVerification,
)
from recipeboxer.models.domain import CardRegion, CardRole, VisualFingerprint
from recipeboxer.models.failures import (
    BudgetExceeded,
    ExtractionUnavailable,
    FailureReason,
    FingerprintUnavailable,
    PipelineStage,
    SemanticVerificationUnavailable,
    StageFailure,
    StageUnavailableError,
)

from recipeboxer.models.hitl import CardPairApproval, HITLDecision, HitlItem, HitlItemType
from recipeboxer.models.pipeline import (
    FailedRecipe,
    PipelineStartRequest,
    PipelineState,
    ProgressMetrics,
)
from recipeboxer.models.recipe import RecipeSchema
from recipeboxer.storage.cache import FingerprintCache
from recipeboxer.vision.fingerprint import GeminiVisualExtractor

logger = logging.getLogger(__name__)


def _coerce_approval_regions(approval: Any) -> List[CardRegion]:
    """Extracts and validates CardRegion entries from an approval object."""
    raw_regions = getattr(approval, "regions", None) or []
    out: List[CardRegion] = []
    for reg in raw_regions:
        if isinstance(reg, CardRegion):
            out.append(reg)
        elif isinstance(reg, dict):
            out.append(CardRegion.model_validate(reg))
        elif hasattr(reg, "model_dump"):
            out.append(CardRegion.model_validate(reg.model_dump()))
    return out


def _find_region_for_card(
    regions: Sequence[CardRegion], card_id: str, total_cards: int
) -> Optional[CardRegion]:
    """Finds the CardRegion targeting a specific parent card ID."""
    for reg in regions:
        if reg.parent_card_id == card_id:
            return reg
    if total_cards == 1 and len(regions) == 1 and not regions[0].parent_card_id:
        return regions[0]
    return None


def _claim_key_for_card(
    card_id: str, reg: Optional[CardRegion]
) -> Tuple[str, Optional[str], Optional[Tuple[float, ...]]]:
    """Builds a deduplication key distinguishing whole cards vs distinct sub-regions."""
    if reg is None:
        return (card_id, None, None)
    rid = reg.region_id.strip() if reg.region_id else None
    bbox_key: Optional[Tuple[float, ...]] = None
    if reg.bbox is not None and len(reg.bbox) == 4:
        bbox_key = tuple(round(float(v), 6) for v in reg.bbox)
    if not rid and bbox_key is None:
        return (card_id, None, None)
    return (card_id, rid, bbox_key)


def _valid_auto_split_regions(
    fp: Optional[VisualFingerprint],
    *,
    max_regions: int = 8,
) -> List[CardRegion]:
    """Returns validated split CardRegions for a multi-recipe card in auto-approve mode."""
    if fp is None or getattr(fp, "contains_multiple_recipes", False) is not True:
        return []
    if is_likely_reject(fp) or getattr(fp, "degraded", False) is True:
        return []

    card_id = getattr(fp, "card_id", "") or ""
    raw_regions = getattr(fp, "proposed_regions", None) or []

    valid_bbox_regions: List[CardRegion] = []
    seen_bboxes: set[Tuple[float, float, float, float]] = set()
    seen_ids: set[str] = set()

    for idx, reg in enumerate(raw_regions):
        bbox = getattr(reg, "bbox", None)
        if bbox is None or len(bbox) != 4:
            continue
        try:
            ymin, xmin, ymax, xmax = (float(v) for v in bbox)
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (ymin, xmin, ymax, xmax)):
            continue
        if not (0.0 <= ymin < ymax <= 1.0 and 0.0 <= xmin < xmax <= 1.0):
            continue
        if (ymax - ymin) < 0.05 or (xmax - xmin) < 0.05:
            continue
        bbox_key = (round(ymin, 2), round(xmin, 2), round(ymax, 2), round(xmax, 2))
        if bbox_key in seen_bboxes:
            continue
        seen_bboxes.add(bbox_key)

        base_rid = (getattr(reg, "region_id", None) or "").strip() or f"{card_id}_reg_{len(valid_bbox_regions) + 1}"
        rid = base_rid
        suffix = 2
        while rid in seen_ids:
            rid = f"{base_rid}_{suffix}"
            suffix += 1
        seen_ids.add(rid)

        label = getattr(reg, "label", None)
        label_clean = str(label).strip() if label and str(label).strip() else None
        valid_bbox_regions.append(
            CardRegion(
                region_id=rid,
                parent_card_id=card_id,
                bbox=(ymin, xmin, ymax, xmax),
                label=label_clean,
                role=getattr(reg, "role", None),
            )
        )
        if len(valid_bbox_regions) >= max_regions:
            break

    if len(valid_bbox_regions) >= 2:
        return valid_bbox_regions

    # Fallback: title-scoped splits when bbox proposals are absent or insufficient
    raw_titles = getattr(fp, "visible_titles", None) or []
    dedup_titles: List[str] = []
    seen_titles: set[str] = set()
    for t in raw_titles:
        t_clean = str(t).strip()
        if t_clean and t_clean.lower() not in seen_titles:
            seen_titles.add(t_clean.lower())
            dedup_titles.append(t_clean)
            if len(dedup_titles) >= min(max_regions, 6):
                break

    if len(dedup_titles) >= 2:
        return [
            CardRegion(
                region_id=f"{card_id}_title_{idx + 1}",
                parent_card_id=card_id,
                bbox=None,
                label=title,
            )
            for idx, title in enumerate(dedup_titles)
        ]

    return []


def _looks_like_incoming_continuation(
    reg: CardRegion,
    fp: Optional[VisualFingerprint],
    prev_last_reg: Optional[CardRegion],
    prev_title: Optional[str] = None,
) -> bool:
    """True when the first region on a multi-recipe face looks like a continuation from the prior card."""
    label_raw = getattr(reg, "label", None)
    label_clean = str(label_raw).strip() if label_raw else ""
    if not label_clean:
        return True
    label_low = label_clean.lower()
    if any(cue in label_low for cue in ("cont", "continued", "part 2", "page 2", "part 3", "page 3")):
        return True
    prev_label_raw = getattr(prev_last_reg, "label", None) if prev_last_reg is not None else prev_title
    prev_label = str(prev_label_raw).strip().lower() if prev_label_raw else ""
    if prev_label and (label_low == prev_label or label_low in prev_label or prev_label in label_low):
        return True

    raw_titles = list(getattr(fp, "visible_titles", None) or [])
    if getattr(fp, "visible_title", None):
        raw_titles.append(fp.visible_title)
    visible_set = {str(t).strip().lower() for t in raw_titles if str(t or "").strip()}
    bbox = getattr(reg, "bbox", None)
    ymin = float(bbox[0]) if (bbox is not None and len(bbox) == 4) else 0.0

    # If regs[0] is a separate titled recipe starting below a top margin (ymin >= 0.08),
    # it is NOT the incoming continuation itself (the top continuation strip was omitted).
    if visible_set and label_low in visible_set and ymin >= 0.08:
        return False

    if getattr(fp, "text_cut_off_start", False) is True:
        return True
    if visible_set and label_low not in visible_set:
        return True
    return False


def build_auto_approvals(
    proposals: Sequence[CorrelationProposal],
    fingerprints: Dict[str, VisualFingerprint],
) -> Tuple[List[CardPairApproval], List[str]]:
    """Builds Stage 4 auto-approvals, skipping LIKELY_REJECT/REJECT and splitting multi-recipe pages."""
    approvals: List[CardPairApproval] = []
    skipped_card_ids: List[str] = []

    for p in proposals:
        action = str(getattr(p, "recommended_action", "") or "").strip().upper()
        cids = list(getattr(p, "ordered_card_ids", None) or [])
        if action in ("LIKELY_REJECT", "REJECT"):
            for cid in cids:
                if cid not in skipped_card_ids:
                    skipped_card_ids.append(cid)
            continue

        explicit_regions = _coerce_approval_regions(p)
        if explicit_regions:
            approvals.append(
                CardPairApproval(
                    proposal_id=p.proposal_id,
                    card_ids=cids,
                    decision=HITLDecision.APPROVE,
                    regions=explicit_regions,
                )
            )
            continue

        if len(cids) == 1:
            fp = fingerprints.get(cids[0])
            split_regions = _valid_auto_split_regions(fp)
            if len(split_regions) >= 2:
                for idx, reg in enumerate(split_regions):
                    approvals.append(
                        CardPairApproval(
                            proposal_id=f"{p.proposal_id}_reg_{idx + 1}",
                            card_ids=[cids[0]],
                            decision=HITLDecision.APPROVE,
                            regions=[reg],
                        )
                    )
                continue

        if len(cids) >= 2:
            bbox_regions_by_cid: Dict[str, List[CardRegion]] = {
                cid: [r for r in _valid_auto_split_regions(fingerprints.get(cid)) if r.bbox is not None]
                for cid in cids
            }
            if not any(len(regs) >= 2 for regs in bbox_regions_by_cid.values()):
                approvals.append(
                    CardPairApproval(
                        proposal_id=p.proposal_id,
                        card_ids=cids,
                        decision=HITLDecision.APPROVE,
                    )
                )
                continue

            # Decompose chain into distinct multi-card recipe spans split at every multi-recipe page.
            emitted_segments: List[Tuple[List[str], List[CardRegion]]] = []
            consumed_by_cid: Dict[str, set[int]] = {cid: set() for cid in cids}
            seg_cids: List[str] = []
            seg_regions: List[CardRegion] = []
            seg_last_reg: Optional[CardRegion] = None
            seg_label: Optional[str] = None

            for i, cid in enumerate(cids):
                fp = fingerprints.get(cid)
                regs = bbox_regions_by_cid[cid]
                if len(regs) < 2:
                    seg_cids.append(cid)
                    if not seg_label:
                        vt = (getattr(fp, "visible_title", None) or "").strip()
                        if vt:
                            seg_label = vt
                    seg_last_reg = None
                    continue

                # Multi-recipe page: close any active incoming segment first.
                if seg_cids:
                    seg_cids.append(cid)
                    first_reg = regs[0]
                    if _looks_like_incoming_continuation(first_reg, fp, seg_last_reg, prev_title=seg_label):
                        seg_regions.append(first_reg)
                        consumed_by_cid[cid].add(0)
                    elif (
                        fp is not None
                        and starts_with_incoming_continuation(fp)
                        and first_reg.bbox is not None
                        and float(first_reg.bbox[0]) >= 0.08
                    ):
                        # Synthesize a non-overlapping top-strip continuation region without consuming regs[0].
                        top_ymax = min(1.0, round(float(first_reg.bbox[0]) + 0.01, 6))
                        synth_label = (
                            (getattr(seg_last_reg, "label", None) or "").strip()
                            or (seg_label or "").strip()
                            or "Continuation"
                        )
                        existing_rids = {r.region_id for r in regs}
                        synth_rid = f"{cid}_top_cont"
                        suffix = 2
                        while synth_rid in existing_rids:
                            synth_rid = f"{cid}_top_cont_{suffix}"
                            suffix += 1
                        seg_regions.append(
                            CardRegion(
                                region_id=synth_rid,
                                parent_card_id=cid,
                                bbox=(0.0, 0.0, top_ymax, 1.0),
                                label=synth_label,
                            )
                        )
                    # Otherwise: whole-card fallback for cid (no region attached, regs[0] remains unconsumed).
                    emitted_segments.append((seg_cids, seg_regions))
                    seg_cids = []
                    seg_regions = []
                    seg_last_reg = None
                    seg_label = None

                # If there is a following card, start a new outgoing segment from this page's bottom region.
                if i < len(cids) - 1:
                    last_idx = len(regs) - 1
                    last_reg = regs[last_idx]
                    seg_cids = [cid]
                    seg_regions = [last_reg]
                    seg_last_reg = last_reg
                    seg_label = (getattr(last_reg, "label", None) or "").strip() or None
                    consumed_by_cid[cid].add(last_idx)

            if seg_cids:
                emitted_segments.append((seg_cids, seg_regions))

            for s_idx, (s_cids, s_regs) in enumerate(emitted_segments):
                seg_prop_id = p.proposal_id if len(emitted_segments) == 1 else f"{p.proposal_id}_seg_{s_idx + 1}"
                approvals.append(
                    CardPairApproval(
                        proposal_id=seg_prop_id,
                        card_ids=s_cids,
                        decision=HITLDecision.APPROVE,
                        regions=s_regs,
                    )
                )

            for cid in cids:
                regs = bbox_regions_by_cid[cid]
                if len(regs) < 2:
                    continue
                for r_idx, reg in enumerate(regs):
                    if r_idx in consumed_by_cid[cid]:
                        continue
                    approvals.append(
                        CardPairApproval(
                            proposal_id=f"{p.proposal_id}_{cid}_reg_{r_idx + 1}",
                            card_ids=[cid],
                            decision=HITLDecision.APPROVE,
                            regions=[reg],
                        )
                    )
            continue

        approvals.append(
            CardPairApproval(
                proposal_id=p.proposal_id,
                card_ids=cids,
                decision=HITLDecision.APPROVE,
            )
        )

    return approvals, skipped_card_ids


class ConcurrentGroupingEngine(GroupingEngine):
    """Thin compatibility alias for :class:`GroupingEngine` (WP-UP3).

    Historically this class re-implemented ``group()`` as a stale copy of the engine (hard-coded k=5,
    uncalibrated chain confidence from raw SetVerifier output, ``None`` standalone confidence and
    missing the verified-positive-edge fix), so improvements to ``correlation/engine.py`` never
    reached production. Bounded set-verification concurrency now lives in ``GroupingEngine.group``
    itself; this subclass MUST NOT override ``group``. ``tests/test_wp_up3_single_path.py`` guards
    against the drift recurring.
    """


class RecipeBoxerAgent:
    """Coordinates multi-stage recipe card digitization using Google Antigravity patterns."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        cache: Optional[FingerprintCache] = None,
        visual_extractor: Optional[Any] = None,
        semantic_verifier: Optional[GeminiSemanticVerifier] = None,
        pairing_optimizer: Optional[PairingOptimizer] = None,
        recipe_extractor: Optional[Any] = None,
        csv_exporter: Optional[PlanToEatExporter] = None,
        grouping_engine: Optional[GroupingEngine] = None,
    ) -> None:
        """Initialize the agent orchestrator with required sub-stage components."""
        self.settings = settings or get_settings()
        self.cache = cache or FingerprintCache(self.settings.cache_db_path)
        self.visual_extractor = visual_extractor or GeminiVisualExtractor()
        self.semantic_verifier = semantic_verifier or GeminiSemanticVerifier()
        self.pairing_optimizer = pairing_optimizer or PairingOptimizer(verifier=self.semantic_verifier)
        self.grouping_engine = grouping_engine or ConcurrentGroupingEngine()
        self.recipe_extractor = recipe_extractor or RecipeExtractor()
        self.csv_exporter = csv_exporter or PlanToEatExporter()
        try:
            from recipeboxer.ai.embeddings import create_embedder
            self.embedder = create_embedder(self.settings)
        except Exception:
            self.embedder = None

    def run_in_background(self, session: PipelineSession) -> asyncio.Task:
        """Launches the complete digitization pipeline in a background asyncio task.

        Args:
            session: Configured PipelineSession instance.

        Returns:
            asyncio.Task running the background orchestration workflow.
        """
        task = asyncio.create_task(self.run_pipeline(session))
        session.pipeline_task = task
        return task

    def start_pipeline(self, session: PipelineSession) -> asyncio.Task:
        """Alias for run_in_background."""
        return self.run_in_background(session)

    def _has_usable_model_or_client(self, session: PipelineSession) -> bool:
        """Determines if a model client or usable API key is present for analysis (INV-AC6, D5)."""
        # Injected client or mock directly on session
        if session.mock_client is not None:
            return True
        if session.extractor is not None:
            return True
        if session.verifier is not None:
            return True
        if session.optimizer is not None:
            return True
        if session.recipe_extractor_fn is not None:
            return True
        if hasattr(session, "config") and session.config:
            if isinstance(session.config, dict):
                if session.config.get("mock_client"):
                    return True
                if is_usable_gemini_key(session.config.get("gemini_api_key")):
                    return True
            elif is_usable_gemini_key(getattr(session.config, "gemini_api_key", None)):
                return True
        if hasattr(session, "settings") and session.settings is not None and not isinstance(session.settings, Settings):
            return True

        # Injected clients on agent components (LLMClient or mock client)
        for comp in (self.visual_extractor, self.semantic_verifier, self.recipe_extractor):
            if comp is not None:
                if getattr(comp, "llm_client", None) is not None:
                    return True
                if getattr(comp, "client", None) is not None:
                    return True

        # Custom / mock component instances passed to agent
        if self.visual_extractor is not None and not isinstance(self.visual_extractor, GeminiVisualExtractor):
            return True
        if self.recipe_extractor is not None and not isinstance(self.recipe_extractor, RecipeExtractor):
            return True

        # Usable Gemini API key
        extra_keys = [
            getattr(session.settings, "gemini_api_key", None),
            getattr(self.visual_extractor, "api_key", None),
            getattr(self.recipe_extractor, "api_key", None),
        ]
        return has_usable_gemini_key(self.settings, extra_keys=extra_keys)

    def _load_baseline(
        self, session: PipelineSession
    ) -> Tuple[Optional[Any], Dict[str, Any], List[RecipeSchema]]:
        """Loads baseline manifest, card hashes, and existing recipes for incremental duplicate skipping."""
        baseline_path = (
            session.baseline_project_path
            or getattr(session.config, "baseline_project_path", None)
            or (session.config.get("baseline_project_path") if isinstance(session.config, dict) else None)
        )
        baseline_sid = (
            session.baseline_session_id
            or getattr(session.config, "baseline_session_id", None)
            or (session.config.get("baseline_session_id") if isinstance(session.config, dict) else None)
        )

        if not baseline_path and not baseline_sid:
            return None, {}, []

        baseline_cards_by_hash: Dict[str, Any] = {}
        baseline_recipes: List[RecipeSchema] = []
        manifest_obj: Optional[Any] = None

        if baseline_path:
            p = Path(baseline_path)
            if not p.exists() or not p.is_file():
                raise FileNotFoundError(f"Baseline .recipeboxer project archive not found: '{baseline_path}'")

            import zipfile
            from recipeboxer.storage.archive import validate_archive_manifest

            try:
                with zipfile.ZipFile(p, "r") as zf:
                    if "manifest.json" not in zf.namelist():
                        raise ValueError(f"Archive '{baseline_path}' is missing required 'manifest.json'")
                    manifest_bytes = zf.read("manifest.json")
                    manifest_obj = validate_archive_manifest(manifest_bytes)
            except Exception as exc:
                raise ValueError(f"Failed to read baseline archive '{baseline_path}': {exc}") from exc

            for c in manifest_obj.cards:
                if c.sha256_hash:
                    baseline_cards_by_hash[c.sha256_hash.lower()] = c

            for r in manifest_obj.recipes:
                baseline_recipes.append(
                    RecipeSchema(
                        recipe_id=r.recipe_id,
                        title=r.title,
                        description=r.description,
                        yield_servings=r.yield_servings,
                        prep_time=r.prep_time,
                        cook_time=r.cook_time,
                        total_time=r.total_time,
                        ingredients=r.ingredients,
                        directions=r.directions,
                        tags=r.tags,
                        source_notes=r.source_notes,
                        card_ids=r.card_ids,
                        image_urls=r.image_urls,
                        created_at=r.created_at,
                        updated_at=r.updated_at,
                    )
                )

        elif baseline_sid:
            from recipeboxer.storage.session_store import SessionStore
            store = SessionStore(self.settings.cache_db_path)
            detail = store.get_session_detail(baseline_sid)
            if detail is None:
                raise ValueError(f"Baseline session '{baseline_sid}' not found in database.")

            for c in detail.cards:
                c_hash = c.get("sha256_hash") if isinstance(c, dict) else getattr(c, "sha256_hash", None)
                if c_hash:
                    baseline_cards_by_hash[str(c_hash).lower()] = c

            baseline_recipes = list(detail.recipes)

        return manifest_obj, baseline_cards_by_hash, baseline_recipes

    async def run_pipeline(self, session: PipelineSession) -> None:
        """Executes all stages of the RecipeBoxer pipeline sequentially."""
        try:
            # -------------------------------------------------------------
            # Stage 1: Ingestion, Baseline Loading & Duplicate Partitioning
            # -------------------------------------------------------------
            session.state = PipelineState.INGESTING

            manifest_obj, baseline_cards_by_hash, baseline_recipes = self._load_baseline(session)
            session.baseline_manifest = manifest_obj
            session.baseline_recipes = list(baseline_recipes)

            cards = list(session.cards)
            if not cards:
                # Check for remote source provider
                src_provider = getattr(session.config, "source_provider", None)
                if isinstance(session.config, dict) and not src_provider:
                    src_provider = session.config.get("source_provider")

                if src_provider and src_provider.lower() not in ("local", ""):
                    from recipeboxer.sources.base import SourceProviderConfig
                    from recipeboxer.sources.registry import get_source_provider
                    from recipeboxer.storage.cache import RemoteAssetCache

                    src_container = getattr(session.config, "source_container_id", None)
                    src_items = getattr(session.config, "source_item_ids", None)
                    src_cfg = getattr(session.config, "source_config", None)
                    if isinstance(session.config, dict):
                        src_container = src_container or session.config.get("source_container_id")
                        src_items = src_items or session.config.get("source_item_ids")
                        src_cfg = src_cfg or session.config.get("source_config")

                    cfg_obj = None
                    if isinstance(src_cfg, dict):
                        cfg_obj = SourceProviderConfig(**src_cfg)
                    elif isinstance(src_cfg, SourceProviderConfig):
                        cfg_obj = src_cfg

                    provider = get_source_provider(src_provider, config=cfg_obj)
                    staging_dir = self.settings.cache_dir / "sessions" / session.session_id / "scans"
                    staging_dir.mkdir(parents=True, exist_ok=True)

                    if not src_items:
                        list_res = await provider.list_items(container_id=src_container)
                        src_items = [it.id for it in list_res.items]

                    asset_cache = RemoteAssetCache(self.settings.cache_db_path)
                    cards = await provider.stream_download_items(
                        item_ids=src_items,
                        target_dir=staging_dir,
                        concurrency=self.settings.max_concurrency,
                        asset_cache=asset_cache,
                    )
                    if not cards:
                        raise ValueError(f"No recipe card scans could be retrieved from source provider '{src_provider}'")
                else:
                    scans_dir = self._resolve_scans_dir(session.config)
                    scans_path = Path(scans_dir)

                    if not scans_path.exists() or not scans_path.is_dir():
                        raise FileNotFoundError(f"Scans directory does not exist: '{scans_dir}'")

                    cards = scan_card_directory(
                        scans_path,
                        supported_extensions=self.settings.supported_image_extensions,
                    )

                    if not cards:
                        raise ValueError(f"No supported recipe card image scans found in '{scans_dir}'")

            effective_cache = session.cache or self.cache

            # Partition cards into skipped duplicate cards vs new cards
            skipped_cards: List[ScannedCard] = []
            new_cards: List[ScannedCard] = []

            for card in cards:
                card_hash = card.sha256_hash.lower() if card.sha256_hash else ""
                if card_hash and card_hash in baseline_cards_by_hash:
                    skipped_cards.append(card)
                    base_c = baseline_cards_by_hash[card_hash]

                    fp = getattr(base_c, "fingerprint", None)
                    if fp is None and isinstance(base_c, dict):
                        fp = base_c.get("fingerprint") or base_c.get("metadata")

                    if fp is not None:
                        if isinstance(fp, dict):
                            fp = VisualFingerprint.model_validate(fp)
                        else:
                            fp = fp.model_copy()
                        fp.card_id = card.card_id
                        fp.image_path = str(card.file_path)
                        if card.capture_meta is not None:
                            fp.capture = card.capture_meta.model_copy()
                        session.fingerprints[card.card_id] = fp
                        if effective_cache:
                            try:
                                effective_cache.put(fp.model_copy(update={"capture": None}))
                            except Exception:
                                pass
                    else:
                        cached_fp = effective_cache.get_by_hash(card_hash) if effective_cache else None
                        if cached_fp:
                            cached_fp = cached_fp.model_copy()
                            cached_fp.card_id = card.card_id
                            cached_fp.image_path = str(card.file_path)
                            if card.capture_meta is not None:
                                cached_fp.capture = card.capture_meta.model_copy()
                            session.fingerprints[card.card_id] = cached_fp
                else:
                    new_cards.append(card)

            session.cards = cards
            session.scanned_paths = [Path(c.file_path) for c in cards]
            session.skipped_cards = skipped_cards
            session.new_cards = new_cards
            session.progress_metrics.total_scans = len(cards)
            session.progress_metrics.skipped_cards = len(skipped_cards)
            session.progress_metrics.newly_processed_cards = len(new_cards)
            session.progress_metrics.baseline_recipes_count = len(baseline_recipes)
            session.progress_metrics.fingerprinted = len(session.fingerprints)

            logger.info(
                f"[{session.session_id}] Stage 1 Complete: {len(cards)} total scans, "
                f"{len(skipped_cards)} skipped duplicates, {len(new_cards)} new cards, "
                f"{len(baseline_recipes)} baseline recipes."
            )

            if session.is_cancelled:
                session.state = PipelineState.CANCELLED
                session.end_time = time.monotonic()
                return

            # -------------------------------------------------------------
            # INV-AC6, D5: Fail Fast if No Usable Key and No Injected Client
            # -------------------------------------------------------------
            if not self._has_usable_model_or_client(session):
                no_key_failure = StageFailure(
                    stage=PipelineStage.FINGERPRINT,
                    reason=FailureReason.NO_API_KEY,
                    message="No Gemini API key or injected LLM client available. Analysis is blocked. Please configure an API key to proceed.",
                    card_ids=[c.card_id for c in session.cards],
                    retryable=False,
                    details={"blocked_by": "INV-AC6"},
                )
                session.add_failure(no_key_failure)
                session.enqueue_hitl_failure(no_key_failure)
                session.state = PipelineState.FAILED
                session.error_message = no_key_failure.message
                session.errors.append(no_key_failure.message)
                session.end_time = time.monotonic()
                logger.warning(f"[{session.session_id}] Analysis blocked: {no_key_failure.message}")
                return

            # -------------------------------------------------------------
            # Stage 2: Visual Fingerprinting (Processed ONLY for new cards)
            # -------------------------------------------------------------
            cards_to_fingerprint = [
                c for c in new_cards
                if c.card_id not in session.fingerprints
            ]
            if cards_to_fingerprint:
                session.state = PipelineState.FINGERPRINTING
                ingestion_config = self._resolve_ingestion_config(session.config)
                extractor_fn = self._resolve_extractor_callable(session)
                ext_target = session.extractor or self.visual_extractor
                stage2_llm_client = self._resolve_session_llm_client(session, ext_target=ext_target)

                async def _fingerprint_progress(prog: IngestionProgress) -> None:
                    session.progress_metrics.fingerprinted = len(skipped_cards) + prog.processed_cards

                runner = IngestionRunner(
                    config=ingestion_config,
                    cache=effective_cache,
                    extractor_fn=extractor_fn,
                )

                try:
                    if (
                        getattr(stage2_llm_client, "use_batch_api", False) is True
                        and hasattr(ext_target, "extract_batch")
                    ):
                        batch_fps = await ext_target.extract_batch(
                            cards_to_fingerprint,
                            cache=effective_cache,
                            llm_client=stage2_llm_client,
                        )
                        ingestion_result = IngestionResult(
                            fingerprints=batch_fps,
                            total_cards=len(cards_to_fingerprint),
                            newly_extracted=len(batch_fps),
                        )
                        session.progress_metrics.fingerprinted = len(skipped_cards) + len(batch_fps)
                    else:
                        ingestion_result = await runner.run(
                            cards=cards_to_fingerprint,
                            progress_callback=_fingerprint_progress,
                            cancellation_token=session.cancellation_token,
                        )
                except BudgetExceeded as be:
                    logger.warning(f"[{session.session_id}] Budget exceeded during fingerprinting: {be}")
                    fail = be.to_failure()
                    session.add_failure(fail)
                    budget_item = HitlItem(
                        item_id=f"hitl_budget_{uuid.uuid4().hex[:8]}",
                        item_type=HitlItemType.BUDGET,
                        kind="budget",
                        stage="FINGERPRINT",
                        card_ids=[c.card_id for c in new_cards],
                        failure=fail,
                        needs_review=True,
                        message=str(be),
                    )
                    session.enqueue_hitl_item(budget_item)
                    resumed = await session.pause_for_hitl()
                    if not resumed or session.is_cancelled:
                        session.state = PipelineState.CANCELLED
                        session.end_time = time.monotonic()
                        return
                    ingestion_result = IngestionResult(fingerprints=[], failures=[fail])
                except StageUnavailableError as sue:
                    fail = sue.to_failure()
                    session.add_failure(fail)
                    session.enqueue_hitl_failure(fail)
                    ingestion_result = IngestionResult(
                        fingerprints=[],
                        failed_cards=[(c.card_id, str(sue)) for c in new_cards],
                        failures=[fail],
                    )
                except Exception as exc:
                    fail = StageFailure(
                        stage=PipelineStage.FINGERPRINT,
                        reason=FailureReason.UNKNOWN,
                        message=f"Fingerprinting failed: {exc}",
                        card_ids=[c.card_id for c in new_cards],
                        retryable=False,
                        details={"error_type": type(exc).__name__},
                    )
                    session.add_failure(fail)
                    session.enqueue_hitl_failure(fail)
                    ingestion_result = IngestionResult(
                        fingerprints=[],
                        failed_cards=[(c.card_id, str(exc)) for c in new_cards],
                        failures=[fail],
                    )

                if session.is_cancelled:
                    session.state = PipelineState.CANCELLED
                    session.end_time = time.monotonic()
                    return

                # Record stage failures from runner and check for budget exceeded
                budget_failures = [
                    f for f in getattr(ingestion_result, "failures", [])
                    if f.reason == FailureReason.BUDGET_EXCEEDED
                ]
                if budget_failures:
                    b_fail = budget_failures[0]
                    if b_fail not in session.failures:
                        session.add_failure(b_fail)
                    budget_item = HitlItem(
                        item_id=f"hitl_budget_{uuid.uuid4().hex[:8]}",
                        item_type=HitlItemType.BUDGET,
                        kind="budget",
                        stage="FINGERPRINT",
                        card_ids=b_fail.card_ids,
                        failure=b_fail,
                        needs_review=True,
                        message=b_fail.message or "Budget exceeded during fingerprinting",
                    )
                    session.enqueue_hitl_item(budget_item)
                    resumed = await session.pause_for_hitl()
                    if not resumed or session.is_cancelled:
                        session.state = PipelineState.CANCELLED
                        session.end_time = time.monotonic()
                        return

                for failure in getattr(ingestion_result, "failures", []):
                    if failure not in session.failures:
                        session.add_failure(failure)
                        session.enqueue_hitl_failure(failure)


                # Wire ScannedCard.capture_meta -> VisualFingerprint.capture for all Stage 2 fingerprints
                # (including mock/cached extractors). Note: fp.pixel (compute_pixel_features) is
                # intentionally left opt-in/unwired here because calibration_default.json's UP3 models
                # were fitted without fp.pixel (llr_ink_hue / llr_aspect_ratio have zero variance/weight
                # and paper_lab / ruling rely on Gemini's WB-aware descriptors).
                card_by_id = {c.card_id: c for c in cards}
                for fp in ingestion_result.fingerprints:
                    src_card = card_by_id.get(fp.card_id)
                    if src_card is not None and src_card.capture_meta is not None and fp.capture is None:
                        fp.capture = src_card.capture_meta.model_copy()
                    session.fingerprints[fp.card_id] = fp
                session.progress_metrics.fingerprinted = len(session.fingerprints)

                # Count degraded fingerprints (degraded=True)
                degraded_count = sum(
                    1 for fp in session.fingerprints.values()
                    if getattr(fp, "degraded", False) is True or (isinstance(fp, dict) and fp.get("degraded") is True)
                )
                session.degraded_fingerprints_count = degraded_count
                session.progress_metrics.degraded_fingerprints = degraded_count

                if not session.fingerprints and not session.failures:
                    raise RuntimeError("Visual fingerprinting yielded 0 valid fingerprints.")
            else:
                logger.info(
                    f"[{session.session_id}] Stage 2 Fingerprinting bypassed: 0 new cards to process."
                )

            # -------------------------------------------------------------
            # Stage 3: Two-Stage Correlation & Pairing Optimization
            # -------------------------------------------------------------
            if new_cards and not session.proposals:
                session.state = PipelineState.CORRELATING
                new_fps = [session.fingerprints[c.card_id] for c in new_cards if c.card_id in session.fingerprints]

                # 1. Build ImageProvider from session.cards and fingerprints
                path_map: Dict[str, Any] = {}
                for c in session.cards:
                    c_path = getattr(c, "file_path", None) or getattr(c, "path", None)
                    if getattr(c, "card_id", None) and c_path:
                        path_map[c.card_id] = c_path
                        path_map[Path(c_path).name] = c_path
                for fp in new_fps:
                    if fp.card_id and getattr(fp, "image_path", None):
                        path_map[fp.card_id] = fp.image_path
                image_provider = FileImageProvider(path_map)

                # 2. Determine execution strategy: custom optimizer / mock adapter vs GroupingEngine
                use_custom_optimizer = False
                custom_optimizer = None

                if session.optimizer is not None and not isinstance(session.optimizer, PairingOptimizer):
                    use_custom_optimizer = True
                    custom_optimizer = session.optimizer
                elif session.mock_client is not None and hasattr(session.mock_client, "verify_correlation"):
                    use_custom_optimizer = True
                    custom_optimizer = self._build_mock_optimizer(session, new_fps)
                elif session.optimizer is not None and isinstance(session.optimizer, PairingOptimizer):
                    use_custom_optimizer = True
                    custom_optimizer = session.optimizer

                try:
                    if use_custom_optimizer and custom_optimizer is not None:
                        if isinstance(custom_optimizer, PairingOptimizer):
                            correlation_result = await custom_optimizer.optimize(new_fps)
                        else:
                            correlation_result = await self._run_custom_optimizer(custom_optimizer, new_fps)
                    else:
                        engine = session.grouping_engine or self.grouping_engine
                        eff_llm_client = self._resolve_session_llm_client(
                            session,
                            ext_target=getattr(session, "extractor", None),
                        )
                        scan_order_mode = self._resolve_scan_order_mode(session.config)

                        grouping_result = await engine.group(
                            fps=new_fps,
                            images=image_provider,
                            llm_client=eff_llm_client,
                            settings=session.settings,
                            embedder=getattr(self, "embedder", None),
                            scan_order_mode=scan_order_mode,
                        )
                        session.grouping_result = grouping_result
                        correlation_result = CorrelationResult(
                            proposals=grouping_result.proposals,
                            unmatched_card_ids=[],
                        )
                except BudgetExceeded as be:
                    logger.warning(f"[{session.session_id}] Budget exceeded during correlation: {be}")
                    fail = be.to_failure()
                    session.add_failure(fail)
                    budget_item = HitlItem(
                        item_id=f"hitl_budget_{uuid.uuid4().hex[:8]}",
                        item_type=HitlItemType.BUDGET,
                        kind="budget",
                        stage="CORRELATION",
                        card_ids=[fp.card_id for fp in new_fps],
                        failure=fail,
                        needs_review=True,
                        message=str(be),
                    )
                    session.enqueue_hitl_item(budget_item)
                    resumed = await session.pause_for_hitl()
                    if not resumed or session.is_cancelled:
                        session.state = PipelineState.CANCELLED
                        session.end_time = time.monotonic()
                        return
                    if use_custom_optimizer and custom_optimizer is not None:
                        if isinstance(custom_optimizer, PairingOptimizer):
                            correlation_result = await custom_optimizer.optimize(new_fps)
                        else:
                            correlation_result = await self._run_custom_optimizer(custom_optimizer, new_fps)
                    else:
                        grouping_result = await engine.group(
                            fps=new_fps,
                            images=image_provider,
                            llm_client=eff_llm_client,
                            settings=session.settings,
                            embedder=getattr(self, "embedder", None),
                            scan_order_mode=scan_order_mode,
                        )
                        session.grouping_result = grouping_result
                        correlation_result = CorrelationResult(
                            proposals=grouping_result.proposals,
                            unmatched_card_ids=[],
                        )
                except StageUnavailableError as sue:
                    fail = sue.to_failure()
                    session.add_failure(fail)
                    session.enqueue_hitl_failure(fail)
                    correlation_result = CorrelationResult(
                        proposals=[],
                        unmatched_card_ids=[fp.card_id for fp in new_fps],
                    )

                except Exception as exc:
                    fail = StageFailure(
                        stage=PipelineStage.CORRELATION,
                        reason=FailureReason.UNKNOWN,
                        message=f"Correlation optimization failed: {exc}",
                        card_ids=[fp.card_id for fp in new_fps],
                        retryable=False,
                        details={"error_type": type(exc).__name__},
                    )
                    session.add_failure(fail)
                    session.enqueue_hitl_failure(fail)
                    correlation_result = CorrelationResult(
                        proposals=[],
                        unmatched_card_ids=[fp.card_id for fp in new_fps],
                    )

                if session.is_cancelled:
                    session.state = PipelineState.CANCELLED
                    session.end_time = time.monotonic()
                    return

                session.proposals = list(correlation_result.proposals)
                session.unmatched_card_ids = list(correlation_result.unmatched_card_ids)

                assigned_ids = {cid for p in session.proposals for cid in p.ordered_card_ids}
                for cid in correlation_result.unmatched_card_ids:
                    if cid not in assigned_ids and cid in session.fingerprints:
                        fp = session.fingerprints[cid]
                        unmatched_proposal = CorrelationProposal(
                            proposal_id=f"prop_{uuid.uuid4().hex[:8]}",
                            ordered_card_ids=[cid],
                            part_count=1,
                            transition_scores=[],
                            heuristic_score=0.0,
                            semantic_score=0.0,
                            # RT3-03 (INV-AC4): the fingerprint role confidence is not grouping evidence;
                            # a grouping-failure fallback has no evidence-based confidence.
                            confidence=None,
                            is_standalone=True,
                            continuity_explanation="Unmatched card presented as standalone candidate for human review.",
                            recommended_action="STANDALONE",
                        )
                        session.proposals.append(unmatched_proposal)
                        assigned_ids.add(cid)

                session.unassigned_cards = [
                    session.fingerprints[cid]
                    for cid in correlation_result.unmatched_card_ids
                    if cid in session.fingerprints
                ]
            elif not session.proposals:
                session.proposals = []
                session.unmatched_card_ids = []
                session.unassigned_cards = []
                session.progress_metrics.proposals = 0
                logger.info(
                    f"[{session.session_id}] Stage 3 Correlation bypassed: 0 new cards to correlate."
                )

            # Surface degraded fingerprints and unverified proposals (INV-AC4)
            if session.proposals:
                unverified_count = 0
                for p in session.proposals:
                    is_unverified = getattr(p, "semantic_verified", None) is False or (
                        isinstance(p, dict) and p.get("semantic_verified") is False
                    )
                    has_degraded_card = any(
                        getattr(session.fingerprints.get(cid), "degraded", False) is True or (
                            isinstance(session.fingerprints.get(cid), dict) and session.fingerprints[cid].get("degraded") is True
                        )
                        for cid in p.ordered_card_ids
                    )
                    if is_unverified:
                        unverified_count += 1

                    if is_unverified or has_degraded_card:
                        try:
                            object.__setattr__(p, "needs_review", True)
                        except Exception:
                            pass
                        if p.recommended_action not in ("REJECT", "LIKELY_REJECT"):
                            p.recommended_action = "NEEDS_REVIEW"
                        flag_reasons = []
                        if is_unverified:
                            flag_reasons.append("unverified semantic continuity")
                        if has_degraded_card:
                            flag_reasons.append("degraded card fingerprint")
                        flag_str = f" [NEEDS REVIEW: {', '.join(flag_reasons)}]"
                        if flag_str not in p.continuity_explanation:
                            p.continuity_explanation = (p.continuity_explanation + flag_str).strip()
                    else:
                        try:
                            object.__setattr__(p, "needs_review", False)
                        except Exception:
                            pass

                session.unverified_proposals_count = unverified_count
                session.progress_metrics.unverified_proposals = unverified_count
                session.progress_metrics.proposals = len(session.proposals)

                # Populate HITL queue items for proposals
                for p in session.proposals:
                    reasons = []
                    if getattr(p, "semantic_verified", None) is False:
                        reasons.append("UNVERIFIED_SEMANTIC")
                    if any(getattr(session.fingerprints.get(cid), "degraded", False) is True for cid in p.ordered_card_ids):
                        reasons.append("DEGRADED_FINGERPRINT")

                    item = HitlItem(
                        item_id=p.proposal_id,
                        item_type=HitlItemType.PROPOSAL,
                        kind="PROPOSAL",
                        stage="CORRELATION",
                        card_ids=p.ordered_card_ids,
                        proposal_id=p.proposal_id,
                        proposal=p,
                        needs_review=getattr(p, "needs_review", False),
                        review_reasons=reasons,
                        message=p.continuity_explanation or "Correlation proposal awaiting review",
                    )
                    session.enqueue_hitl_item(item)

            # -------------------------------------------------------------
            # Stage 4: Human-in-the-Loop (HITL) Pause Boundary
            # -------------------------------------------------------------
            if session.state == PipelineState.FAILED or session.is_cancelled:
                return

            auto_approve = False
            if hasattr(session.config, "auto_approve"):
                auto_approve = bool(session.config.auto_approve)
            elif isinstance(session.config, dict):
                auto_approve = bool(session.config.get("auto_approve", False))

            if session.proposals:
                if auto_approve:
                    approvals, skipped_card_ids = build_auto_approvals(
                        session.proposals, session.fingerprints
                    )
                    session.approvals = approvals
                    approved_cids = {cid for app in approvals for cid in app.ordered_card_ids}
                    existing_unmatched = set(session.unmatched_card_ids)
                    existing_unassigned = {
                        getattr(fp, "card_id", None) for fp in session.unassigned_cards
                    }
                    skipped_unassigned = 0
                    for cid in skipped_card_ids:
                        if cid in approved_cids:
                            continue
                        skipped_unassigned += 1
                        if cid not in existing_unmatched:
                            session.unmatched_card_ids.append(cid)
                            existing_unmatched.add(cid)
                        if cid in session.fingerprints and cid not in existing_unassigned:
                            session.unassigned_cards.append(session.fingerprints[cid])
                            existing_unassigned.add(cid)
                    auto_split_cards = len(
                        {
                            app.ordered_card_ids[0]
                            for app in approvals
                            if getattr(app, "regions", None) and len(app.ordered_card_ids) == 1
                        }
                    )
                    if skipped_unassigned or auto_split_cards:
                        logger.info(
                            f"[{session.session_id}] Stage 4 auto-approve: {len(approvals)} approvals "
                            f"(skipped {skipped_unassigned} LIKELY_REJECT/REJECT card(s), "
                            f"auto-split {auto_split_cards} multi-recipe card(s))."
                        )
                    session.progress_metrics.approved = len(session.approvals)
                    session.state = PipelineState.EXTRACTING
                else:
                    resumed = await session.pause_for_hitl()
                    if not resumed or session.is_cancelled:
                        session.state = PipelineState.CANCELLED
                        session.end_time = time.monotonic()
                        return
            else:
                logger.info(
                    f"[{session.session_id}] Stage 4 HITL bypassed: No new proposals requiring human review."
                )

            # -------------------------------------------------------------
            # Stage 5: Multimodal Structured Recipe Extraction
            # -------------------------------------------------------------
            newly_extracted_recipes: List[RecipeSchema] = []

            if session.approvals:
                session.state = PipelineState.EXTRACTING
                session.progress_metrics.extracted = 0

                raw_approvals_list = list(session.approvals)
                # Defense-in-depth duplicate-card approval guard: ensure no whole card_id
                # (or identical sub-region) is extracted into two different non-rejected
                # approved recipes (preferring OVERRIDE, then order). Distinct CardRegions
                # on the same parent_card_id are allowed for multi-recipe pages.
                prioritized = sorted(
                    enumerate(raw_approvals_list),
                    key=lambda item: (0 if getattr(item[1], "decision", None) == HITLDecision.OVERRIDE else 1, item[0]),
                )
                claimed_keys: set[Tuple[str, Optional[str], Optional[Tuple[float, ...]]]] = set()
                deduped_by_idx: Dict[int, List[str]] = {}
                for idx, approval in prioritized:
                    if approval.decision == HITLDecision.REJECT or getattr(approval, "is_rejected", False):
                        continue
                    cids = list(
                        getattr(approval, "ordered_card_ids", None)
                        or getattr(approval, "card_ids", None)
                        or []
                    )
                    approval_regions = _coerce_approval_regions(approval)
                    unique_cids: List[str] = []
                    for cid in dict.fromkeys(cids):
                        reg = _find_region_for_card(approval_regions, cid, len(cids))
                        claim_key = _claim_key_for_card(cid, reg)
                        if claim_key in claimed_keys:
                            logger.warning(
                                f"[{session.session_id}] Duplicate card/region '{claim_key}' in approval "
                                f"'{getattr(approval, 'proposal_id', idx)}' skipped to prevent double extraction."
                            )
                            continue
                        claimed_keys.add(claim_key)
                        unique_cids.append(cid)
                    if unique_cids:
                        deduped_by_idx[idx] = unique_cids

                approvals_list = []
                for idx, approval in enumerate(raw_approvals_list):
                    if idx not in deduped_by_idx:
                        continue
                    filtered_cids = deduped_by_idx[idx]
                    orig_cids = list(
                        getattr(approval, "ordered_card_ids", None)
                        or getattr(approval, "card_ids", None)
                        or []
                    )
                    if filtered_cids != orig_cids and hasattr(approval, "model_copy"):
                        filtered_set = set(filtered_cids)
                        orig_regions = _coerce_approval_regions(approval)
                        update_fields: Dict[str, Any] = {"ordered_card_ids": filtered_cids}
                        if orig_regions:
                            update_fields["regions"] = [
                                r for r in orig_regions
                                if not r.parent_card_id or r.parent_card_id in filtered_set
                            ]
                        approval = approval.model_copy(update=update_fields)
                    approvals_list.append(approval)

                eff_concurrency = (
                    getattr(session.settings, "llm_max_concurrency", None)
                    or getattr(self.settings, "llm_max_concurrency", 8)
                    or 8
                )
                eff_concurrency = max(1, int(eff_concurrency))
                sem = asyncio.Semaphore(eff_concurrency)

                extracted_slots: List[Optional[Union[RecipeSchema, FailedRecipe]]] = [None] * len(approvals_list)

                def _finalize_extracted_recipe(
                    recipe: RecipeSchema,
                    ordered_card_ids: List[str],
                    ordered_fps: List[VisualFingerprint],
                    approval_regions: List[CardRegion],
                ) -> RecipeSchema:
                    recipe.card_ids = ordered_card_ids if ordered_card_ids else [fp.card_id for fp in ordered_fps]
                    recipe.image_urls = [
                        f"/api/cards/{cid}/image?session_id={session.session_id}"
                        for cid in recipe.card_ids
                    ]
                    if approval_regions:
                        recipe.card_regions = list(approval_regions)

                    session_tags: List[str] = []
                    cfg = session.config
                    if hasattr(cfg, "default_tags") and cfg.default_tags:
                        session_tags = list(cfg.default_tags)
                    elif isinstance(cfg, dict) and cfg.get("default_tags"):
                        dt = cfg["default_tags"]
                        if isinstance(dt, list):
                            session_tags = [str(t).strip() for t in dt if str(t).strip()]
                        elif isinstance(dt, str):
                            session_tags = [t.strip() for t in dt.split(",") if t.strip()]
                    elif hasattr(session, "ingestion_config") and session.ingestion_config and session.ingestion_config.default_tags:
                        session_tags = list(session.ingestion_config.default_tags)

                    if session_tags:
                        combined_tags = list(session_tags) + list(recipe.tags or [])
                        recipe.tags = RecipeSchema.clean_and_deduplicate_tags(combined_tags)
                    return recipe

                def _make_failed_slot(
                    ordered_card_ids: List[str],
                    proposal_id: str,
                    fail: StageFailure,
                    message: str,
                    *,
                    description: str,
                ) -> FailedRecipe:
                    session.add_failure(fail)
                    session.enqueue_hitl_failure(
                        stage=PipelineStage.EXTRACTION,
                        card_ids=ordered_card_ids,
                        proposal_id=proposal_id,
                        failure=fail,
                        message=message,
                    )
                    return FailedRecipe(
                        recipe_id=f"rec_failed_{uuid.uuid4().hex[:8]}",
                        title=f"Extraction Failed ({', '.join(ordered_card_ids)})",
                        description=description,
                        card_ids=ordered_card_ids,
                        image_urls=[
                            f"/api/cards/{cid}/image?session_id={session.session_id}"
                            for cid in ordered_card_ids
                        ],
                        status="FAILED",
                        failure=fail,
                    )

                def _notify_and_update_metrics(idx: int) -> None:
                    if extracted_slots[idx] is not None:
                        on_ext = getattr(session, "on_recipe_extracted", None)
                        if callable(on_ext):
                            try:
                                on_ext(extracted_slots[idx])
                            except Exception as cb_exc:
                                logger.warning(f"Error in on_recipe_extracted callback: {cb_exc}")
                    session.progress_metrics.extracted = sum(
                        1 for r in extracted_slots if r is not None and getattr(r, "status", None) != "FAILED"
                    )
                    session.progress_metrics.failed_extractions = sum(
                        1 for r in extracted_slots if r is not None and getattr(r, "status", None) == "FAILED"
                    )

                async def _process_single_approval(idx: int, approval: Any) -> None:
                    if session.is_cancelled:
                        return

                    if approval.decision == HITLDecision.REJECT or getattr(approval, "is_rejected", False):
                        logger.info(f"[{session.session_id}] Skipping rejected proposal {approval.proposal_id}")
                        return

                    ordered_card_ids: List[str] = []
                    if getattr(approval, "ordered_card_ids", None):
                        ordered_card_ids = list(approval.ordered_card_ids)
                    elif getattr(approval, "card_ids", None):
                        ordered_card_ids = list(approval.card_ids)

                    ordered_fps = [
                        session.fingerprints[cid]
                        for cid in ordered_card_ids
                        if cid in session.fingerprints
                    ]

                    if not ordered_fps:
                        logger.warning(
                            f"[{session.session_id}] Missing cards for approval '{approval.proposal_id}' in fingerprints."
                        )
                        return

                    approval_regions = _coerce_approval_regions(approval)
                    extract_kwargs: Dict[str, Any] = {
                        "front_fp": ordered_fps[0] if ordered_fps else None,
                        "back_fp": ordered_fps[1] if len(ordered_fps) > 1 else None,
                        "ordered_fps": ordered_fps,
                    }
                    if approval_regions:
                        extract_kwargs["card_regions"] = approval_regions

                    async with sem:
                        if session.is_cancelled:
                            return
                        try:
                            recipe = await self._extract_single_recipe(
                                session,
                                **extract_kwargs,
                            )
                            if recipe:
                                extracted_slots[idx] = _finalize_extracted_recipe(
                                    recipe, ordered_card_ids, ordered_fps, approval_regions
                                )
                            else:
                                fail = StageFailure(
                                    stage=PipelineStage.EXTRACTION,
                                    reason=FailureReason.INVALID_RESPONSE,
                                    message=f"Recipe extraction returned empty for {ordered_card_ids}",
                                    card_ids=ordered_card_ids,
                                    proposal_id=approval.proposal_id,
                                    retryable=True,
                                    details={"card_ids": ordered_card_ids, "proposal_id": approval.proposal_id},
                                )
                                extracted_slots[idx] = _make_failed_slot(
                                    ordered_card_ids,
                                    approval.proposal_id,
                                    fail,
                                    f"Recipe extraction returned empty for {ordered_card_ids}",
                                    description=f"Recipe extraction returned empty for cards: {ordered_card_ids}",
                                )
                        except BudgetExceeded as be:
                            logger.warning(
                                f"[{session.session_id}] Budget exceeded during recipe extraction for {ordered_card_ids}: {be}"
                            )
                            fail = be.to_failure(proposal_id=approval.proposal_id)
                            session.add_failure(fail)
                            budget_item = HitlItem(
                                item_id=f"hitl_budget_{uuid.uuid4().hex[:8]}",
                                item_type=HitlItemType.BUDGET,
                                kind="budget",
                                stage="EXTRACTION",
                                card_ids=ordered_card_ids,
                                proposal_id=approval.proposal_id,
                                failure=fail,
                                needs_review=True,
                                message=str(be),
                            )
                            session.enqueue_hitl_item(budget_item)
                            resumed = await session.pause_for_hitl()
                            if not resumed or session.is_cancelled:
                                session.state = PipelineState.CANCELLED
                                session.end_time = time.monotonic()
                                return
                            try:
                                recipe = await self._extract_single_recipe(
                                    session,
                                    **extract_kwargs,
                                )
                                if recipe:
                                    extracted_slots[idx] = _finalize_extracted_recipe(
                                        recipe, ordered_card_ids, ordered_fps, approval_regions
                                    )
                            except Exception as retry_exc:
                                logger.error(f"Retry extraction failed after budget resume: {retry_exc}")
                        except Exception as exc:
                            logger.error(
                                f"[{session.session_id}] Recipe extraction failed for {ordered_card_ids}: {exc}"
                            )
                            session.errors.append(f"Extraction failed for {ordered_card_ids}: {str(exc)}")

                            if isinstance(exc, StageUnavailableError):
                                fail = exc.to_failure(proposal_id=approval.proposal_id)
                            else:
                                fail = StageFailure(
                                    stage=PipelineStage.EXTRACTION,
                                    reason=FailureReason.TIMEOUT if "timeout" in str(exc).lower() else FailureReason.UNKNOWN,
                                    message=str(exc),
                                    card_ids=ordered_card_ids,
                                    proposal_id=approval.proposal_id,
                                    retryable=True,
                                    details={"card_ids": ordered_card_ids, "proposal_id": approval.proposal_id},
                                )
                            extracted_slots[idx] = _make_failed_slot(
                                ordered_card_ids,
                                approval.proposal_id,
                                fail,
                                f"Recipe extraction failed for {ordered_card_ids}: {str(exc)}",
                                description=f"Recipe extraction failed: {str(exc)}",
                            )

                        _notify_and_update_metrics(idx)

                ext_override = getattr(session, "extractor", None)
                has_custom_extractor = (
                    bool(session.recipe_extractor_fn)
                    or (
                        ext_override is not None
                        and not isinstance(ext_override, (LLMClient, GeminiVisualExtractor))
                        and (
                            hasattr(ext_override, "extract_cards")
                            or hasattr(ext_override, "extract")
                            or hasattr(ext_override, "extract_recipe")
                            or callable(ext_override)
                        )
                    )
                    or (type(self.recipe_extractor) is not RecipeExtractor)
                )
                stage5_client = None if has_custom_extractor else self._resolve_stage5_llm_client(session)
                use_stage5_batch = bool(
                    not has_custom_extractor
                    and isinstance(stage5_client, LLMClient)
                    and getattr(stage5_client, "use_batch_api", False) is True
                    and approvals_list
                )

                batch_meta: List[Tuple[int, Any, List[str], List[VisualFingerprint], List[CardRegion], ExtractionBatchItem]] = []
                fallback_indices: List[int] = []
                if use_stage5_batch:
                    for idx, approval in enumerate(approvals_list):
                        if approval.decision == HITLDecision.REJECT or getattr(approval, "is_rejected", False):
                            continue
                        ordered_card_ids = list(
                            getattr(approval, "ordered_card_ids", None)
                            or getattr(approval, "card_ids", None)
                            or []
                        )
                        ordered_fps = [
                            session.fingerprints[cid]
                            for cid in ordered_card_ids
                            if cid in session.fingerprints
                        ]
                        if not ordered_fps:
                            logger.warning(
                                f"[{session.session_id}] Missing cards for approval '{approval.proposal_id}' in fingerprints."
                            )
                            continue
                        fps_with_paths = [fp for fp in ordered_fps if getattr(fp, "image_path", None)]
                        face_paths = [Path(fp.image_path) for fp in fps_with_paths]
                        if (
                            len(face_paths) != len(ordered_fps)
                            or not all(p.exists() and p.is_file() for p in face_paths)
                        ):
                            fallback_indices.append(idx)
                            continue

                        approval_regions = _coerce_approval_regions(approval)
                        precomputed_fps = dict(getattr(session, "fingerprints", None) or {})
                        for fp in ordered_fps:
                            if getattr(fp, "card_id", None):
                                precomputed_fps[fp.card_id] = fp
                        modality_hint = next(
                            (fp.script_descriptor for fp in ordered_fps if getattr(fp, "script_descriptor", None)),
                            None,
                        )
                        region_bboxes: Optional[List[Optional[Tuple[float, float, float, float]]]] = None
                        target_recipe_label: Optional[str] = None
                        if approval_regions:
                            region_bboxes = []
                            for fp in fps_with_paths:
                                reg = _find_region_for_card(approval_regions, fp.card_id, len(fps_with_paths))
                                region_bboxes.append(reg.bbox if reg is not None else None)
                            labels = [
                                str(r.label).strip()
                                for r in approval_regions
                                if getattr(r, "label", None) and str(r.label).strip()
                            ]
                            if labels:
                                target_recipe_label = labels[0]

                        b_item = ExtractionBatchItem(
                            face_paths=face_paths,
                            modality_hint=modality_hint,
                            precomputed_fingerprints=precomputed_fps,
                            region_bboxes=region_bboxes,
                            target_recipe_label=target_recipe_label,
                            card_ids=ordered_card_ids,
                        )
                        batch_meta.append((idx, approval, ordered_card_ids, ordered_fps, approval_regions, b_item))

                if use_stage5_batch and batch_meta:
                    eff_settings = getattr(self.recipe_extractor, "settings", None) or session.settings
                    pipeline = ExtractionPipeline(llm_client=stage5_client, settings=eff_settings)
                    try:
                        batch_results = await pipeline.run_batch([entry[5] for entry in batch_meta])
                        for (idx, approval, ordered_card_ids, ordered_fps, approval_regions, _b_item), res in zip(
                            batch_meta, batch_results
                        ):
                            if isinstance(res, Exception):
                                logger.error(
                                    f"[{session.session_id}] Recipe batch extraction failed for {ordered_card_ids}: {res}"
                                )
                                session.errors.append(f"Extraction failed for {ordered_card_ids}: {str(res)}")
                                if isinstance(res, StageUnavailableError):
                                    fail = res.to_failure(proposal_id=approval.proposal_id)
                                else:
                                    fail = StageFailure(
                                        stage=PipelineStage.EXTRACTION,
                                        reason=FailureReason.TIMEOUT if "timeout" in str(res).lower() else FailureReason.UNKNOWN,
                                        message=str(res),
                                        card_ids=ordered_card_ids,
                                        proposal_id=approval.proposal_id,
                                        retryable=True,
                                        details={"card_ids": ordered_card_ids, "proposal_id": approval.proposal_id},
                                    )
                                extracted_slots[idx] = _make_failed_slot(
                                    ordered_card_ids,
                                    approval.proposal_id,
                                    fail,
                                    f"Recipe extraction failed for {ordered_card_ids}: {str(res)}",
                                    description=f"Recipe extraction failed: {str(res)}",
                                )
                            else:
                                recipe = res.recipe
                                if recipe:
                                    extracted_slots[idx] = _finalize_extracted_recipe(
                                        recipe, ordered_card_ids, ordered_fps, approval_regions
                                    )
                            _notify_and_update_metrics(idx)
                    except BudgetExceeded as be:
                        logger.warning(f"[{session.session_id}] Budget exceeded during Stage 5 batch extraction: {be}")
                        all_batch_cids = [cid for entry in batch_meta for cid in entry[2]]
                        fail = be.to_failure()
                        if not fail.card_ids:
                            fail.card_ids = all_batch_cids
                        session.add_failure(fail)
                        budget_item = HitlItem(
                            item_id=f"hitl_budget_{uuid.uuid4().hex[:8]}",
                            item_type=HitlItemType.BUDGET,
                            kind="budget",
                            stage="EXTRACTION",
                            card_ids=all_batch_cids,
                            failure=fail,
                            needs_review=True,
                            message=str(be),
                        )
                        session.enqueue_hitl_item(budget_item)
                        resumed = await session.pause_for_hitl()
                        if not resumed or session.is_cancelled:
                            session.state = PipelineState.CANCELLED
                            session.end_time = time.monotonic()
                            return
                        fallback_indices = [entry[0] for entry in batch_meta] + fallback_indices

                    if fallback_indices:
                        await asyncio.gather(*[_process_single_approval(i, approvals_list[i]) for i in fallback_indices])
                else:
                    await asyncio.gather(*[_process_single_approval(idx, app) for idx, app in enumerate(approvals_list)])

                if session.is_cancelled:
                    session.state = PipelineState.CANCELLED
                    session.end_time = time.monotonic()
                    return

                newly_extracted_recipes = [r for r in extracted_slots if r is not None]
                session.progress_metrics.extracted = len(newly_extracted_recipes)
                session.progress_metrics.failed_extractions = sum(
                    1 for r in newly_extracted_recipes if getattr(r, "status", None) == "FAILED"
                )

            # Stage 5 Unification: Baseline Recipes + Newly Extracted Recipes
            merged_recipes: List[RecipeSchema] = []
            seen_ids: Set[str] = set()

            for r in baseline_recipes:
                merged_recipes.append(r)
                seen_ids.add(r.recipe_id)

            for r in newly_extracted_recipes:
                if r.recipe_id in seen_ids:
                    r.recipe_id = f"rec_{uuid.uuid4().hex[:8]}"
                merged_recipes.append(r)
                seen_ids.add(r.recipe_id)

            session.recipes = merged_recipes
            session.progress_metrics.extracted = len(newly_extracted_recipes)

            # -------------------------------------------------------------
            # Stage 6: Plan To Eat CSV Serialization & Persistence
            # -------------------------------------------------------------
            session.state = PipelineState.EXPORTING
            self.settings.ensure_directories()

            export_file_name = f"recipeboxer_{session.session_id}.csv"
            export_path = self.settings.export_dir / export_file_name

            exporter = self.csv_exporter
            if hasattr(exporter, "export_to_csv_string"):
                csv_text = exporter.export_to_csv_string(session.recipes)
            elif hasattr(exporter, "export_to_csv"):
                csv_text = exporter.export_to_csv(session.recipes)
            else:
                from recipeboxer.exporter.plan_to_eat import serialize_recipes_to_plan_to_eat_csv
                csv_text = serialize_recipes_to_plan_to_eat_csv(session.recipes)

            if hasattr(exporter, "export_to_file"):
                exporter.export_to_file(session.recipes, export_path)
            else:
                export_path.write_text(csv_text, encoding="utf-8")

            session.csv_content = csv_text
            session.csv_output_path = str(export_path.resolve())

            # Persist merged cards and recipes to SQLite SessionStore
            try:
                from recipeboxer.storage.session_store import SessionStore
                store = SessionStore(self.settings.cache_db_path)
                store.save_cards(session.session_id, session.cards)
                store.save_recipes(session.session_id, session.recipes)
                store.save_session(
                    session_id=session.session_id,
                    state=PipelineState.COMPLETED,
                    card_count=len(session.cards),
                    recipe_count=len(session.recipes),
                )
            except Exception as e:
                logger.warning(f"Could not persist completed session to store: {e}")

            session.progress_metrics.percent_complete = 100.0
            session.state = PipelineState.COMPLETED
            session.end_time = time.monotonic()
            logger.info(
                f"[{session.session_id}] Pipeline completed successfully. Export: {session.csv_output_path}"
            )

        except asyncio.CancelledError:
            session.state = PipelineState.CANCELLED
            session.end_time = time.monotonic()
            logger.info(f"[{session.session_id}] Pipeline execution cancelled.")

        except Exception as exc:
            session.state = PipelineState.FAILED
            session.end_time = time.monotonic()
            session.error_message = str(exc)
            session.errors.append(str(exc))
            logger.error(f"[{session.session_id}] Pipeline failed: {exc}", exc_info=True)

    def _resolve_use_batch_api(self, session: PipelineSession) -> bool:
        """Resolves whether Batch API execution is enabled for this session."""
        cfg = getattr(session, "config", None)
        if isinstance(cfg, dict):
            if "use_batch_api" in cfg and cfg["use_batch_api"] is not None:
                return bool(cfg["use_batch_api"])
        elif cfg is not None and hasattr(cfg, "use_batch_api"):
            fields_set = getattr(cfg, "model_fields_set", None)
            if fields_set is None or "use_batch_api" in fields_set:
                return bool(getattr(cfg, "use_batch_api", False))
            if getattr(cfg, "use_batch_api", False):
                return True
        return bool(getattr(getattr(session, "settings", None), "use_batch_api", False))

    @staticmethod
    def _resolve_scan_order_mode(config: Any) -> Any:
        """Extracts scan_order_mode from session config, defaulting to 'unordered'."""
        if isinstance(config, dict):
            val = config.get("scan_order_mode")
            return val if val is not None else "unordered"
        val = getattr(config, "scan_order_mode", None)
        return val if val is not None else "unordered"

    def _resolve_stage5_llm_client(self, session: PipelineSession) -> Optional[Any]:
        """Resolves the active Stage 5 LLMClient for batch vs. realtime extraction."""
        eff_client = session.mock_client
        ext = getattr(session, "extractor", None)
        if eff_client is None and isinstance(ext, LLMClient):
            eff_client = ext
        if eff_client is None and hasattr(self, "llm_client") and getattr(self, "llm_client", None):
            eff_client = self.llm_client
        if eff_client is None and getattr(self.recipe_extractor, "llm_client", None) is not None:
            eff_client = self.recipe_extractor.llm_client
        if eff_client is None and getattr(self.visual_extractor, "llm_client", None) is not None:
            eff_client = self.visual_extractor.llm_client
        if eff_client is None:
            ext_key = getattr(self.recipe_extractor, "api_key", None)
            if is_usable_gemini_key(ext_key) or has_usable_gemini_key(session.settings):
                from recipeboxer.ai.client import create_llm_client
                eff_client = create_llm_client(
                    settings=session.settings,
                    api_key=ext_key if is_usable_gemini_key(ext_key) else None,
                    use_batch_api=self._resolve_use_batch_api(session),
                )
        return eff_client

    def _resolve_session_llm_client(
        self,
        session: PipelineSession,
        *,
        ext_target: Optional[Any] = None,
    ) -> Optional[Any]:
        """Resolves the active LLMClient for a session, forwarding use_batch_api when creating GenAIClient."""
        eff_client = session.mock_client
        if eff_client is None and ext_target is not None:
            if isinstance(ext_target, LLMClient):
                eff_client = ext_target
            elif getattr(ext_target, "llm_client", None):
                eff_client = ext_target.llm_client
        if eff_client is None and hasattr(self.visual_extractor, "llm_client") and self.visual_extractor.llm_client:
            eff_client = self.visual_extractor.llm_client
        if eff_client is None and hasattr(self, "llm_client") and getattr(self, "llm_client", None):
            eff_client = self.llm_client
        if eff_client is None and has_usable_gemini_key(session.settings):
            from recipeboxer.ai.client import create_llm_client
            eff_client = create_llm_client(
                settings=session.settings,
                use_batch_api=self._resolve_use_batch_api(session),
            )
        return eff_client

    def _resolve_scans_dir(self, config: Any) -> str:
        """Extract scans_dir from config object or dict."""
        if hasattr(config, "scans_dir") and config.scans_dir:
            return str(config.scans_dir)
        if hasattr(config, "directory_path") and config.directory_path:
            return str(config.directory_path)
        if hasattr(config, "local_path") and config.local_path:
            return str(config.local_path)
        if hasattr(config, "source_config") and config.source_config:
            if isinstance(config.source_config, dict) and config.source_config.get("local_path"):
                return str(config.source_config["local_path"])
            if hasattr(config.source_config, "local_path") and config.source_config.local_path:
                return str(config.source_config.local_path)
        if isinstance(config, dict):
            if "scans_dir" in config and config["scans_dir"]:
                return str(config["scans_dir"])
            if "directory_path" in config and config["directory_path"]:
                return str(config["directory_path"])
            if "local_path" in config and config["local_path"]:
                return str(config["local_path"])
            if "source_config" in config and isinstance(config["source_config"], dict):
                if config["source_config"].get("local_path"):
                    return str(config["source_config"]["local_path"])
        raise ValueError("Configuration missing required 'scans_dir' parameter.")

    def _resolve_ingestion_config(self, config: Any) -> IngestionConfig:
        """Extract IngestionConfig from configuration."""
        mode = IngestionMode.PARALLEL
        max_concurrency = self.settings.max_concurrency
        slow_batch_size = self.settings.slow_batch_size
        slow_batch_interval_seconds = self.settings.slow_batch_interval_seconds

        if hasattr(config, "mode") and config.mode:
            try:
                mode = IngestionMode(config.mode)
            except ValueError:
                mode = IngestionMode.PARALLEL
        elif isinstance(config, dict) and "mode" in config and config["mode"]:
            try:
                mode = IngestionMode(config["mode"])
            except ValueError:
                mode = IngestionMode.PARALLEL

        if hasattr(config, "max_concurrency") and config.max_concurrency is not None:
            max_concurrency = config.max_concurrency
        elif isinstance(config, dict) and config.get("max_concurrency") is not None:
            max_concurrency = config["max_concurrency"]

        if hasattr(config, "slow_batch_size") and config.slow_batch_size is not None:
            slow_batch_size = config.slow_batch_size
        elif isinstance(config, dict) and config.get("slow_batch_size") is not None:
            slow_batch_size = config["slow_batch_size"]

        if (
            hasattr(config, "slow_batch_interval_seconds")
            and config.slow_batch_interval_seconds is not None
        ):
            slow_batch_interval_seconds = config.slow_batch_interval_seconds
        default_tags = []
        if hasattr(config, "default_tags") and config.default_tags:
            default_tags = list(config.default_tags)
        elif isinstance(config, dict) and config.get("default_tags"):
            dt = config["default_tags"]
            if isinstance(dt, list):
                default_tags = [str(t).strip() for t in dt if str(t).strip()]
            elif isinstance(dt, str):
                default_tags = [t.strip() for t in dt.split(",") if t.strip()]

        return IngestionConfig(
            mode=mode,
            default_tags=default_tags,
            max_concurrency=max_concurrency,
            slow_batch_size=slow_batch_size,
            slow_batch_interval_seconds=slow_batch_interval_seconds,
        )

    def _resolve_extractor_callable(self, session: PipelineSession) -> Callable[..., Any]:
        """Resolves the card fingerprint extraction callable."""
        ext = session.extractor or session.mock_client or self.visual_extractor

        if hasattr(ext, "analyze_fingerprint"):
            # Mock client interface (image_path: Path, sha256_hash: str)
            async def _mock_extractor(card: ScannedCard) -> VisualFingerprint:
                fp = await ext.analyze_fingerprint(Path(card.file_path), card.sha256_hash)
                if not isinstance(fp, VisualFingerprint) and hasattr(fp, "model_dump"):
                    return VisualFingerprint.model_validate(fp.model_dump(mode="json"))
                return fp

            return _mock_extractor

        target = ext or self.visual_extractor
        if hasattr(target, "extract_fingerprint"):
            return target.extract_fingerprint
        if hasattr(target, "fingerprint_card"):
            return target.fingerprint_card
        if hasattr(target, "extract"):
            return target.extract
        if callable(target):
            return target

        if hasattr(self.visual_extractor, "extract_fingerprint"):
            return self.visual_extractor.extract_fingerprint
        if hasattr(self.visual_extractor, "extract"):
            return self.visual_extractor.extract
        if callable(self.visual_extractor):
            return self.visual_extractor

        raise AttributeError(f"Visual extractor '{target}' has no fingerprint extraction method.")

    def _build_mock_optimizer(
        self, session: PipelineSession, fingerprints: List[VisualFingerprint]
    ) -> PairingOptimizer:
        """Adapts mock client into PairingOptimizer with custom semantic verifier."""
        mock = session.mock_client

        class _SessionVerifierAdapter:
            async def verify_correlation(
                self, front_fp: VisualFingerprint, back_fp: VisualFingerprint, heuristic_score: float
            ) -> CorrelationProposal:
                prop = await mock.verify_correlation(front_fp, back_fp, heuristic_score)
                from recipeboxer.models.correlation import CorrelationProposal
                if not isinstance(prop, CorrelationProposal) and hasattr(prop, "model_dump"):
                    return CorrelationProposal.model_validate(prop.model_dump())
                return prop

            async def verify_candidate_proposals(
                self, candidate_pairs: List[Any]
            ) -> List[CorrelationProposal]:
                from recipeboxer.models.correlation import CorrelationProposal
                proposals = []
                for front_fp, back_fp, h_score in candidate_pairs:
                    prop = await mock.verify_correlation(front_fp, back_fp, h_score)
                    if not isinstance(prop, CorrelationProposal) and hasattr(prop, "model_dump"):
                        prop = CorrelationProposal.model_validate(prop.model_dump())
                    proposals.append(prop)
                return proposals

        return PairingOptimizer(verifier=_SessionVerifierAdapter())

    async def _run_custom_optimizer(
        self, optimizer: Any, fingerprints: List[VisualFingerprint]
    ) -> CorrelationResult:
        """Executes a custom optimizer callable or object."""
        if hasattr(optimizer, "optimize"):
            res = optimizer.optimize(fingerprints)
            if asyncio.iscoroutine(res):
                res = await res
            from recipeboxer.models.correlation import CorrelationResult
            if not isinstance(res, CorrelationResult) and hasattr(res, "model_dump"):
                return CorrelationResult.model_validate(res.model_dump())
            return res
        raise ValueError(f"Invalid optimizer instance: {optimizer}")

    async def _extract_single_recipe(
        self,
        session: PipelineSession,
        front_fp: Optional[VisualFingerprint] = None,
        back_fp: Optional[VisualFingerprint] = None,
        ordered_fps: Optional[List[VisualFingerprint]] = None,
        card_regions: Optional[List[CardRegion]] = None,
    ) -> Optional[RecipeSchema]:
        """Extracts a structured recipe schema using session extractor, mock, or default."""
        import inspect

        if ordered_fps is None:
            ordered_fps = []
            if front_fp is not None:
                ordered_fps.append(front_fp)
            if back_fp is not None:
                ordered_fps.append(back_fp)

        primary_front = ordered_fps[0] if ordered_fps else front_fp
        primary_back = ordered_fps[1] if len(ordered_fps) > 1 else back_fp

        recipe = None
        if session.recipe_extractor_fn:
            try:
                sig = inspect.signature(session.recipe_extractor_fn)
                if len(sig.parameters) == 1:
                    res = session.recipe_extractor_fn(ordered_fps)
                else:
                    res = session.recipe_extractor_fn(primary_front, primary_back)
            except Exception:
                res = session.recipe_extractor_fn(ordered_fps)
            recipe = await res if asyncio.iscoroutine(res) else res
        else:
            ext = getattr(session, "extractor", None)
            if (
                ext
                and not isinstance(ext, (LLMClient, GeminiVisualExtractor))
                and (hasattr(ext, "extract_cards") or hasattr(ext, "extract") or hasattr(ext, "extract_recipe"))
            ):
                if hasattr(ext, "extract_cards"):
                    recipe = await ext.extract_cards(ordered_fps)
                elif hasattr(ext, "extract"):
                    recipe = await ext.extract(ordered_fps)
                elif hasattr(ext, "extract_recipe"):
                    try:
                        recipe = await ext.extract_recipe(primary_front, primary_back)
                    except Exception:
                        recipe = await ext.extract_recipe(ordered_fps)
            elif ext and callable(ext) and not isinstance(ext, (LLMClient, GeminiVisualExtractor)):
                try:
                    res = ext(ordered_fps)
                except TypeError:
                    res = ext(primary_front, primary_back)
                recipe = await res if asyncio.iscoroutine(res) else res
            else:
                eff_client = session.mock_client
                if eff_client is None and isinstance(ext, LLMClient):
                    eff_client = ext
                if eff_client is None and hasattr(self, "llm_client"):
                    eff_client = self.llm_client

                extractor = self.recipe_extractor
                if eff_client is not None and getattr(extractor, "client", None) is None and getattr(extractor, "llm_client", None) is None:
                    extractor = RecipeExtractor(
                        llm_client=eff_client,
                        model_name=session.settings.get_stage_model(LLMStage.STRUCTURE),
                        settings=session.settings,
                    )

                used_pipeline_reuse = False
                if type(extractor) is RecipeExtractor and ordered_fps:
                    effective_client = getattr(extractor, "llm_client", None) or eff_client
                    if effective_client is None and is_usable_gemini_key(getattr(extractor, "api_key", None)):
                        from recipeboxer.ai.client import create_llm_client
                        effective_client = create_llm_client(
                            session.settings,
                            api_key=getattr(extractor, "api_key", None),
                            use_batch_api=self._resolve_use_batch_api(session),
                        )
                    fps_with_paths = [
                        fp
                        for fp in ordered_fps
                        if getattr(fp, "image_path", None)
                    ]
                    face_paths = [Path(fp.image_path) for fp in fps_with_paths]
                    if (
                        isinstance(effective_client, LLMClient)
                        and len(face_paths) == len(ordered_fps)
                        and all(p.exists() and p.is_file() for p in face_paths)
                    ):
                        precomputed_fps = dict(getattr(session, "fingerprints", None) or {})
                        for fp in ordered_fps:
                            if getattr(fp, "card_id", None):
                                precomputed_fps[fp.card_id] = fp
                        modality_hint = next(
                            (fp.script_descriptor for fp in ordered_fps if getattr(fp, "script_descriptor", None)),
                            None,
                        )
                        ordered_card_ids = [fp.card_id for fp in ordered_fps if getattr(fp, "card_id", None)]
                        region_bboxes: Optional[List[Optional[Tuple[float, float, float, float]]]] = None
                        target_recipe_label: Optional[str] = None
                        if card_regions:
                            region_bboxes = []
                            for fp in fps_with_paths:
                                reg = _find_region_for_card(card_regions, fp.card_id, len(fps_with_paths))
                                region_bboxes.append(reg.bbox if reg is not None else None)
                            labels = [
                                str(r.label).strip()
                                for r in card_regions
                                if getattr(r, "label", None) and str(r.label).strip()
                            ]
                            if labels:
                                target_recipe_label = labels[0]
                        eff_settings = getattr(extractor, "settings", None) or session.settings
                        pipeline = ExtractionPipeline(llm_client=effective_client, settings=eff_settings)
                        run_kwargs: Dict[str, Any] = {
                            "modality_hint": modality_hint,
                            "precomputed_fingerprints": precomputed_fps,
                            "region_bboxes": region_bboxes,
                        }
                        if target_recipe_label is not None:
                            run_kwargs["target_recipe_label"] = target_recipe_label
                        try:
                            ext_result = await pipeline.run(
                                face_paths,
                                **run_kwargs,
                            )
                        except StageUnavailableError as exc:
                            if not exc.card_ids and ordered_card_ids:
                                exc.card_ids = ordered_card_ids
                            raise
                        recipe = ext_result.recipe
                        if ordered_card_ids and not recipe.card_ids:
                            recipe.card_ids = ordered_card_ids
                        if recipe.card_ids and not recipe.image_urls:
                            recipe.image_urls = [f"/api/cards/{cid}/image" for cid in recipe.card_ids]
                        if card_regions and not recipe.card_regions:
                            recipe.card_regions = list(card_regions)
                        used_pipeline_reuse = True

                if not used_pipeline_reuse:
                    if hasattr(extractor, "extract_cards"):
                        recipe = await extractor.extract_cards(ordered_fps)
                    elif hasattr(extractor, "extract"):
                        recipe = await extractor.extract(ordered_fps)
                    elif hasattr(extractor, "extract_recipe"):
                        try:
                            recipe = await extractor.extract_recipe(primary_front, primary_back)
                        except Exception:
                            recipe = await extractor.extract_recipe(ordered_fps)

        if recipe is not None and not isinstance(recipe, RecipeSchema) and hasattr(recipe, "model_dump"):
            recipe = RecipeSchema.model_validate(recipe.model_dump())
        if recipe is not None and card_regions and not recipe.card_regions:
            recipe.card_regions = list(card_regions)
        return recipe


# Alias for backward compatibility and design harmony
AgentOrchestrator = RecipeBoxerAgent
