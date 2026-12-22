# RecipeBoxer Developer Extension Guide & Integration Playbooks

This guide provides up-to-date, step-by-step playbooks for extending **RecipeBoxer** without violating core system or anti-cheat invariants ([`_agents/INVARIANTS.md`](INVARIANTS.md)): adding source providers, customizing `LLMClient` prompts / Batch API / `GroupingEngine`, building Schema v2 `Recipe` exporters, and integrating with evaluation tooling.

---

## 1. Extension Architecture Overview

```
[ AXIS 1 ]                 [ AXIS 2 ]                        [ AXIS 3 ]                [ AXIS 4 ]
Source Providers           LLM, Prompts, Batch & Grouping    Schema v2 Exporters       Eval & Calibration Tooling
────────────────────       ──────────────────────────────    ─────────────────────     ──────────────────────────
• BaseSourceProvider       • LLMClient.generate /            • Recipe (Schema v2)      • evals.curation_studio
• SourceProviderRegistry     generate_batch (0.5x Batch)     • RecipeSection /         • evals.harness.run
• ScannedCard +            • Versioned prompts/ Markdown       IngredientLine / Step   • evals.score
  capture_meta + EXIF      • GroupingEngine & guards.py      • CardRegion cropping     • evals/calibration_fit.py
```

> [!IMPORTANT]
> Every extension under `recipeboxer/` must strictly obey **INV-AC1..INV-AC6**: never import `tests/`, `evals/`, or `cardforge/`, never inspect filenames/card IDs for semantic hints (`front`, `back`, `card1`), never embed corpus content, and always surface explicit `StageFailure` / `StageUnavailableError` on LLM failure.

---

## 2. Playbook 1: Adding Ingestion Source Providers

Built-in providers registered in `recipeboxer/sources/registry.py` are `local` (`LocalSourceProvider`), `google_photos` (`GooglePhotosProvider`), and `google_drive` (`GoogleDriveProvider`). *(S3/GCS connectors were removed.)*

### 2.1 The `ScannedCard` Contract (`recipeboxer/ingestion/scanner.py`)

All source providers produce validated `ScannedCard` instances with upright EXIF-normalized dimensions (`ImageOps.exif_transpose()`) and optional `CaptureMeta` (wired into `VisualFingerprint.capture` during Stage 2):

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from recipeboxer.models.features import CaptureMeta

@dataclass(frozen=True)
class ScannedCard:
    card_id: str
    file_path: Path
    filename: str = ""
    sha256_hash: str = ""
    file_size_bytes: int = 0
    width: int = 0
    height: int = 0
    format: str = "JPEG"
    mode: str = "RGB"
    capture_meta: Optional[CaptureMeta] = None  # .capture property alias
    natural_sort_index: int = 0
```

> [!TIP]
> Prefer delegating validation to `validate_and_load_card(file_path, natural_sort_index=..., capture_meta=read_capture_meta(file_path))` from `recipeboxer.ingestion.scanner` so SHA-256 hashing, PIL verification, EXIF transposition, and `CaptureMeta` extraction stay consistent across all sources.

### 2.2 Subclassing `BaseSourceProvider` & Registering

Implement `BaseSourceProvider` (`recipeboxer/sources/base.py`) and register it with `SourceProviderRegistry` (`recipeboxer/sources/registry.py`):

```python
from typing import Optional
import httpx

from recipeboxer.sources.base import (
    BaseSourceProvider,
    ListContainersResponse,
    ListItemsResponse,
    SourceCapabilities,
    SourceContainer,
    SourceItem,
    SourceProviderConfig,
)
from recipeboxer.sources.registry import get_source_registry


class WebDavSourceProvider(BaseSourceProvider):
    """Example custom source provider fetching scanned recipe cards from a WebDAV share."""

    provider_id = "webdav"
    name = "WebDAV Share"
    description = "Ingest scanned recipe cards from a self-hosted WebDAV folder."
    capabilities = SourceCapabilities(
        supports_containers=True,
        supports_search=False,
        supports_thumbnails=False,
        requires_auth=True,
    )

    def __init__(self, config: Optional[SourceProviderConfig] = None) -> None:
        super().__init__(config=config)

    async def test_connection(self) -> bool:
        return bool(self.config.endpoint_url and self.config.auth_token)

    async def list_containers(
        self,
        page_size: int = 50,
        page_token: Optional[str] = None,
        parent_id: Optional[str] = None,
        **kwargs,
    ) -> ListContainersResponse:
        return ListContainersResponse(
            containers=[SourceContainer(id="root", name="Root", container_type="folder")]
        )

    async def list_items(
        self,
        container_id: Optional[str] = None,
        query: Optional[str] = None,
        category: Optional[str] = None,
        page_size: int = 50,
        page_token: Optional[str] = None,
        **kwargs,
    ) -> ListItemsResponse:
        # Query remote folder and return paginated SourceItem records
        return ListItemsResponse(items=[])

    async def fetch_thumbnail(self, item_id: str, max_size: int = 256) -> Optional[bytes]:
        return None

    async def download_image(self, item_id: str) -> bytes:
        url = f"{self.config.endpoint_url.rstrip('/')}/{item_id}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers={"Authorization": f"Bearer {self.config.auth_token}"})
            resp.raise_for_status()
            return resp.content

    async def get_metadata(self, item_id: str) -> SourceItem:
        return SourceItem(id=item_id, name=f"{item_id}.jpg", mime_type="image/jpeg")


# BaseSourceProvider provides get_connection_status() and download_and_cache()
# (which caches bytes in RemoteAssetCache and materializes validated ScannedCards).
# Register once during startup or plugin initialization:
get_source_registry().register_provider_class("webdav", WebDavSourceProvider)
```

---

## 3. Playbook 2: Customizing Prompts, `LLMClient`, Batch API & `GroupingEngine`

### 3.1 Using `LLMClient`, `LLMRequest` & `generate_batch()` (`recipeboxer/ai/client.py`)

Never make raw `httpx` REST calls to Gemini endpoints from stage modules. All model calls must flow through `LLMClient` (`GenAIClient` in production, `ScriptedLLMClient` in tests) so `PriceTable`, `CostLedger`, `BudgetGuard`, MIME sniffing, empty-response retries, and `--batch` 0.5× execution all work automatically:

```python
from typing import List
from pydantic import BaseModel

from recipeboxer.ai.client import ImagePart, LLMClient, LLMRequest, LLMStage, TextPart
from recipeboxer.config import DEFAULT_FLASH_MODEL
from recipeboxer.prompts import get_prompt
from recipeboxer.vision.preprocessing import normalize_exif_orientation_bytes


class CustomNoteExtraction(BaseModel):
    margin_notes: List[str]
    handwriting_era_hint: str


async def extract_margin_notes_batch(
    client: LLMClient,
    card_images: List[bytes],
    model: str = DEFAULT_FLASH_MODEL,  # "gemini-4-hydrogen" (or DEFAULT_PRO_MODEL = "gemini-4-neon")
) -> List[CustomNoteExtraction]:
    """Run a structured multimodal extraction across many cards using LLMClient.generate_batch()."""
    prompt = get_prompt("transcribe_handwritten_v1")  # SHA-256 versioned Markdown prompt
    requests = [
        LLMRequest(
            stage=LLMStage.TRANSCRIBE,
            model=model,
            system_instruction=prompt.text,
            parts=[
                ImagePart(data=normalize_exif_orientation_bytes(raw_bytes)),
                TextPart(text="Extract margin annotations and provenance notes only."),
            ],
            response_model=CustomNoteExtraction,
            temperature=0.0,
            thinking_budget=256,
        )
        for raw_bytes in card_images
    ]
    # Automatically routes through GeminiBatchRunner (0.5x cost) when client has batch mode enabled,
    # or falls back to bounded realtime concurrency otherwise.
    responses = await client.generate_batch(requests, allow_partial_errors=False)
    return [resp.parsed for resp in responses]
```

### 3.2 Adding or Versioning Prompts (`recipeboxer/prompts/`)

1. Add a Markdown file under `recipeboxer/prompts/` (e.g. `my_stage_v1.md`).
2. Load it via `record = get_prompt("my_stage_v1")`. `record.version` is the 8-hex SHA-256 digest of the trimmed prompt text—always store it in `Recipe.provenance.prompt_versions` for reproducibility.
3. Never embed corpus titles, fixture paths, or card-ID patterns in prompts (enforced by `tests/anticheat/test_canaries.py::test_canary_prompt_leak_scan`).
4. Model tier defaults are configured centrally in `recipeboxer/config.py` (`QUALITY_PROFILES` and `PROFILE_PARAMS` across `economy`, `balanced`, `best`, defaulting to `gemini-4-hydrogen` / `gemini-4-neon`).

### 3.3 Extending Correlation & `GroupingEngine` (`recipeboxer/correlation/`)

Card correlation runs through the single canonical `GroupingEngine.group()` path (`recipeboxer/correlation/engine.py`)—do **not** introduce parallel grouping pipelines or legacy `PairingOptimizer` heuristic weight overrides:

```python
from recipeboxer.ai.client import LLMClient
from recipeboxer.correlation.engine import FileImageProvider, GroupingEngine
from recipeboxer.correlation.semantic import SetVerifier
from recipeboxer.models.domain import VisualFingerprint
from recipeboxer.models.pipeline import ScanOrderMode


async def run_grouping(
    client: LLMClient,
    fingerprints: list[VisualFingerprint],
    image_paths: dict[str, str],
    *,
    scan_order_mode: ScanOrderMode = ScanOrderMode.UNORDERED,
):
    verifier = SetVerifier(llm_client=client, use_text_first=True)
    engine = GroupingEngine(set_verifier=verifier)
    return await engine.group(
        fingerprints,
        images=FileImageProvider(image_paths),
        llm_client=client,
        scan_order_mode=scan_order_mode,
    )
```

Key extension points inside `recipeboxer/correlation/`:
- **Pairwise Physical & Content Evidence (`evidence.py`, `content.py`, `background.py`)**: Add new collection-relative features to `DeckBackground.fit()` and `compute_raw_features()` (respecting grayscale-aware `paper_lab`, ruled-front→unruled-back neutrality, and `deck_idf` weighting).
- **Screening Recall (`ranking.py`)**: Extend candidate pool recall (alongside lexical/continuation recall and physical `show_through >= 0.12`) without adding capture-order bias to the `rank` model.
- **Guards & Continuation Chaining (`guards.py`, `linkmodel.py`, `optimizer.py`)**: Preserve back-note exemption from `is_nonrecipe()`, OOD strict-mode verification rules, explicit-`False` singleton stub rejection, and `starts_with_incoming_continuation()` / `node_costs` continuation metadata for multi-recipe pages.
- **Refitting Calibration Models (`evals/calibration_fit.py`)**: Refit `recipeboxer/correlation/calibration_default.json` strictly on synthetic / T0 decks (`assert_not_forbidden_path()` blocks T1–T4 and `evals/vault/`). `fit_recipe_model_with_cv()` enforces `min_feature_std=0.03` so near-constant features receive zero weight.

### 3.4 Adding Domain Normalizers (`recipeboxer/extraction/normalize.py` & `agent/skills/`)

Deterministic post-extraction normalizers live in `recipeboxer/extraction/normalize.py` and domain skill parsers (`recipeboxer/agent/skills/vintage_handwriting_ocr/parser.py`, `print_clipping_extractor/parser.py`):
- **Invariant**: Write exclusively to `normalized_*` fields (`normalized_text`, `normalized_quantity`, `normalized_unit`); **never overwrite `original_text`**.
- `Recipe.to_scoring_dict()` automatically surfaces normalized quantities and units when `normalized_text` is populated.
- Promotional lines are moved to `recipe.notes` with a warning rather than silently deleted.

---

## 4. Playbook 3: Adding New Export Format Serializers (Schema v2 `Recipe`)

RecipeBoxer ships **9 built-in exporters** in `recipeboxer/exporter/`: `plan_to_eat.py`, `json_ld.py`, `json_export.py`, `docx_export.py`, `pdf_export.py`, `markdown_export.py`, `cooklang.py`, `paprika.py`, and `google_docs.py`, plus `curation.py` (5 grouping presets) and `image_utils.py` (`CardRegion` cropping and PDF XObject deduplication).

### 4.1 Schema v2 `Recipe` Structure (`recipeboxer/models/recipe.py`)

All exporters consume Schema v2 `Recipe` (`RecipeSchema` is kept as a backward-compatible alias):
- Structured sections: `recipe.sections: List[RecipeSection]` where each section has `name: Optional[str]`, `ingredients: List[IngredientLine]`, and `steps: List[Step]`.
- `IngredientLine`: `original_text`, `normalized_text`, `quantity`, `normalized_quantity`, `unit`, `normalized_unit`, `item`, `preparation`, `note`, `source_face`, `legibility`, `illegible_spans`.
- `Step`: `original_text`, `text`, `normalized_text`, `confidence`, `source_face`, `legibility`, `illegible_spans`.
- Provenance & metadata: `title`, `title_is_inferred`, `description`, `prep_time`, `cook_time`, `total_time`, `yield_value`, `tags`, `notes` (`List[TextSpan]`), `card_ids`, `card_regions`, `provenance`, `warnings`.

### 4.2 Implementing a Custom Exporter (Example: `YamlRecipeExporter`)

Create `recipeboxer/exporter/yaml_export.py`:

```python
from pathlib import Path
from typing import List, Union
import json

from recipeboxer.models.recipe import Recipe


class YamlRecipeExporter:
    """Example custom exporter serializing Schema v2 Recipe objects to clean YAML."""

    def __init__(self, encoding: str = "utf-8") -> None:
        self.encoding = encoding

    def _format_single(self, recipe: Recipe) -> str:
        lines: List[str] = [
            f"title: {json.dumps(recipe.title)}",
            f"yield: {json.dumps(recipe.yield_value.original_text if recipe.yield_value else '')}",
            "sections:",
        ]
        for section in recipe.sections:
            lines.append(f"  - name: {json.dumps(section.name or '')}")
            lines.append("    ingredients:")
            for ing in section.ingredients:
                text = ing.normalized_text or ing.original_text
                lines.append(f"      - {json.dumps(text)}")
            lines.append("    steps:")
            for step in section.steps:
                text = step.normalized_text or step.original_text
                lines.append(f"      - {json.dumps(text)}")
        if recipe.notes:
            lines.append("notes:")
            for note in recipe.notes:
                lines.append(f"  - {json.dumps(note.text)}")
        return "\n".join(lines) + "\n"

    def export_to_string(self, recipes: Union[Recipe, List[Recipe]]) -> str:
        items = [recipes] if isinstance(recipes, Recipe) else list(recipes)
        return "\n---\n".join(self._format_single(r) for r in items)

    def export_to_file(self, recipes: Union[Recipe, List[Recipe]], output_path: Union[str, Path]) -> Path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.export_to_string(recipes), encoding=self.encoding)
        return out

    def export_to_bytes(self, recipes: Union[Recipe, List[Recipe]]) -> bytes:
        return self.export_to_string(recipes).encode(self.encoding)

    def validate_export(self, content: str) -> bool:
        return "title:" in content and "sections:" in content
```

### 4.3 Registering Backend Route & Frontend Export Tab

1. **Backend (`recipeboxer/api/routes.py`)**: Export via `GET` and `POST` `/api/export/<format>`, parsing curation options via `_extract_curation_params()` (`recipe_order`, `grouping_preset`, `include_section_dividers`, `include_toc`, `toc_title`) and delegating ordering/grouping to `recipeboxer/exporter/curation.py`. If your format embeds images, use `recipeboxer/exporter/image_utils.py` to crop `recipe.card_regions` (`CardRegion` bboxes) cleanly.
2. **Frontend (`frontend/src/components/export/ExportDialog.tsx` & `frontend/src/utils/api.ts`)**: Add the format tile, preview component, and download handler, then add Vitest coverage in `frontend/tests/export.test.tsx` and rebuild via `cd frontend && npm run build`.

---

## 5. Playbook 4: Evaluation Tooling & Eval Curation Studio

All evaluation, vault curation, and calibration fitting code lives under `evals/` (strictly isolated from `recipeboxer/`):

- **Eval Curation Studio (`evals/curation_studio/`)**:
  ```bash
  # Launch with deep-link straight to Final Output Review vs GT
  python -m evals.curation_studio --run phase3b_t3_batch --filter low_score --open

  # Launch directly to Spot-Check Reviewer for a vault tier
  python -m evals.curation_studio --tier T3 --deck d01 --mode unreviewed --open

  # Launch Eval Set Builder for staging a new deck
  python -m evals.curation_studio --tab builder --open
  ```
  Studio keeps review feedback and staged drafts outside the repository (`~/.cache/recipeboxer_curation` by default, override via `--feedback-dir`).
- **Black-Box Harness & Scorer (`evals/harness/run.py`, `evals/score.py`)**:
  ```bash
  # Run headless SUT in strict sandbox with 0.5x Batch API pricing
  python -m evals.harness.run --tier T1 --out evals/reports/my_run --profile balanced --batch --budget-usd 5.00

  # Score against encrypted vault GT (requires RB_EVAL_AGE_KEY_FILE outside repo)
  python -m evals.score --tier T1 --outputs evals/reports/my_run --report evals/reports/my_report --feedback aggregate
  ```
- **Calibration Fitting (`evals/calibration_fit.py`)**:
  - Fits `pre`, `rank`, `link`, `single`, `multi`, and `recipe` models (`fit_recipe_model_with_cv(..., min_feature_std=0.03)`).
  - Never pass T1–T4 or `evals/vault/` paths—`assert_not_forbidden_path()` raises `AssertionError` immediately.
