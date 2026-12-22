# RecipeBoxer System Architecture & Technical Specification

This document provides a comprehensive technical breakdown of the **RecipeBoxer** platform architecture, covering both the Python backend and the React 18+ TypeScript frontend Single Page Application (SPA). For the ML/correlation mathematical deep dive and prompt/budget specification, see also [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md).

---

## 1. High-Level System Architecture

RecipeBoxer is structured as a decoupled, multi-stage pipeline designed for physical card digitization, collection-relative sequence correlation, asynchronous human verification, and 7-stage structured recipe extraction.

```
+-----------------------------------------------------------------------------------------------+
|                                INGESTION SOURCES & CONNECTORS                                 |
|   • Local Filesystem Directory Scans (.jpg, .jpeg, .png, .webp, .tif/.tiff, .bmp, .heic/.heif)|
|   • Google Photos Library API (OAuth2 connector; Coming Soon in UI)                           |
|   • Google Drive Folder Connector (OAuth2 connector; Coming Soon in UI)                       |
|   • Baseline .recipeboxer Archives (Incremental Ingestion with SHA-256 Duplicate-Skipping)   |
|   • Capture & Transfer Workflow: CAPTURING.md (EXIF preservation + upright orientation)       |
+-----------------------------------------------------------------------------------------------+
                                               │
                                               ▼
+-----------------------------------------------------------------------------------------------+
|                                     PYTHON BACKEND RUNTIME                                    |
|                                                                                               |
|  +─────────────────────────────────────────────────────────────────────────────────────────+  |
|  |                  Google Antigravity SDK Orchestrator (RecipeBoxerAgent)                 |  |
|  +─────────────────────────────────────────────────────────────────────────────────────────+  |
|                                              │                                                |
|       ┌───────────────────┬──────────────────┴────────────────────┬───────────────────┐       |
|       ▼                   ▼                                       ▼                   ▼       |
|  [ Stage 1 ]        [ Stage 2 ]                             [ Stage 3 ]         [ Stage 4 ]   |
|  INGESTION & DUP-   FINGERPRINTING & UPFRONT OCR            CORRELATION         HITL BARRIER  |
|  SKIPPING           • EXIF Orientation Normalization        (GroupingEngine)    • Async Event |
|  • BaseSource-        (exif_transpose + bytes norm)         • DeckBackground +    Pause Barrier|
|    Provider         • CV Preprocessing & Pixel Features       Deck-IDF Weight   • Compare Zoom |
|  • SHA-256 Skip     • Ink Density (Blank Card Detection)    • Grayscale LAB &     & Filtered  |
|  • ScannedCard      • Upfront full_transcript +               Ruled/Unruled       Candidate UI|
|  • EXIF capture_meta  content_category + Multi-Recipe Flag    Neutrality        • Page Split  |
|    -> fp.capture    • Optional Batch API (generate_batch)   • Show-Through &      (CardRegion)|
|                       (SQLite FingerprintCache; transient     Lexical Recall    • Headless    |
|                        capture stripped on cache write)     • SetVerifier         auto_approve|
|                                                               (Text-First +       LIKELY_REJ  |
|                                                               Multimodal Esc.)    + 2+/3+     |
|                                                             • Guards, OOD Floor   Spread Split|
|                                                             • path_cover + Rescue             |
|                                                                                       │       |
|       ┌───────────────────────────────────────────────────────────────────────────────┘       |
|       ▼                                                                                       |
|  [ Stage 5 ]                                                [ Stage 6 ]                       |
|  7-STAGE EXTRACTION (ExtractionPipeline)                    CURATION & EXPORTERS (9 Formats)  |
|  • Prepare -> Transcribe -> Structure -> Repair ->          • Export Curation (5 Presets,     |
|    Ground -> Normalize -> Consistency                         Drag-and-Drop Reordering)       |
|  • Clean Upfront Transcript Reuse (ocr_confidence >= 0.80)  • Section Dividers & Styled TOCs  |
|  • Batch Mode (run_batch: Transcribe/Struct/Consistency)    • Plan To Eat CSV / Schema.org    |
|  • (from directions) strip; archaic units & ditto chains    • DOCX, PDF (XObject dedup), MD,  |
|  • Schema v2 Recipe (RecipeSchema alias) & to_scoring_dict    Cooklang, Paprika, JSON, GDocs  |
|                                                                                               |
|  +─────────────────────────────────────────────────────────────────────────────────────────+  |
|  |             Persistence Layer (SQLite WAL Mode + RLock + .recipeboxer Archives)         |  |
|  |  • FingerprintCache & RemoteAssetCache: sha256_hash -> cached assets & fingerprints     |  |
|  |  • SessionStore: sessions, session_cards, session_proposals, session_recipes, batch_jobs|  |
|  |  • Archive Engine: .recipeboxer ZIP (manifest.json + content-addressed scans/ + notes)  |  |
|  +─────────────────────────────────────────────────────────────────────────────────────────+  |
|  |                     FastAPI ASGI Layer & Server-Sent Events (SSE)                       |  |
|  |  • REST Endpoints: /api/pipeline/*, /api/hitl/*, /api/recipes/*, /api/export/*,         |  |
|  |                    /api/sources/*, /api/project/*, /api/settings/*                      |  |
|  |  • SSE Stream: /api/events (Real-time telemetry, spend, state transitions, keep-alives) |  |
|  |  • Static Asset Host: /assets -> recipeboxer/api/static/assets                          |  |
|  |  • SPA Catch-All: /{full_path} -> recipeboxer/api/static/index.html (with /api 404 guard)|  |
|  +─────────────────────────────────────────────────────────────────────────────────────────+  |
+-----------------------------------------------------------------------------------------------+
                                               │
                                  REST / SSE / Static Assets
                                               │
                                               ▼
+-----------------------------------------------------------------------------------------------+
|                                REACT 18+ TYPESCRIPT SPA FRONTEND                              |
|                                                                                               |
|  • Interactive Onboarding Tutorial: 6-step spotlight walkthrough, keyboard nav, persistent tour|
|  • Custom Hooks: useSSE, useKeyboard, useImageViewer, useRecipeForm, useTheme               |
|  • Ingestion & Source Switcher: Local Dropzone, Baseline Project Selector, Batch Mode Toggle|
|  • Interactive Image Viewer: Pan, Zoom (0.25x-5x), 90° Stepped Rotation, CSS Filters          |
|  • Rapid HITL Workspace: Side-by-side comparison, Hotkeys, Candidate Drawer, Multi-Card Tray, |
|    CandidateCompareModal, MultiRecipeSplitModal, LIKELY_REJECT triage                         |
|  • Split-Screen Recipe Review: Side-by-side card inspection, legibility badges & live form    |
|  • Multi-Format Export Dialog: Curation Toolbar (Drag & drop reordering, presets), 9 formats, |
|    Save Project As (.recipeboxer), and Merge into Existing Project                            |
+-----------------------------------------------------------------------------------------------+
```

---

## 2. Python Backend Architecture

### 2.1 Google Antigravity SDK Orchestration & LLM Client Layer

- **`RecipeBoxerAgent` (`recipeboxer/agent/orchestrator.py`)**:
  - Central coordinator managing asynchronous session tasks (`run_in_background(session)` $\rightarrow$ `asyncio.Task`).
  - Coordinates `IngestionRunner`, `GeminiVisualExtractor`, `GroupingEngine`, `ExtractionPipeline`, `SessionStore`, and exporters across the 6-stage lifecycle.
  - Provides `build_auto_approvals()` for headless `--auto-approve` runs (skipping `LIKELY_REJECT`/`REJECT` cards and auto-splitting multi-recipe pages across 2+ and 3+ page spreads).
- **`PipelineSession` & `SessionManager` (`recipeboxer/agent/session.py`)**:
  - Encapsulates mutable runtime state (cards, fingerprints, correlation proposals, approvals, extracted recipes, `StageFailure` records, token telemetry, and progress metrics).
  - Controls pipeline pausing and resumption through cooperative `asyncio.Event` primitives (`approval_event` and `cancellation_event`).
- **`LLMClient` & Batch Execution (`recipeboxer/ai/client.py`, `recipeboxer/ai/batch.py`, `recipeboxer/ai/cost.py`)**:
  - Production defaults (`recipeboxer/config.py`): `gemini-4-hydrogen` (Flash tier), `gemini-4-neon` (Pro tier / `JUDGE` / `best`), `gemini-3.5-flash-lite` (`economy` lightweight stages), `gemini-3.6-flash` (self-consistency secondary read), `gemini-embedding-2` (embeddings).
  - `LLMClient.generate_batch()` routes Stage 2 (`FINGERPRINT`), Stage 3 (`SET_VERIFY`), and Stage 5 (`TRANSCRIBE`, `STRUCTURE`, flagged `CONSISTENCY`) calls through `GeminiBatchRunner` (`--batch`) for a **0.5× API discount** (tracked per call via `is_batch` in `ledger.json` and SQLite `batch_jobs`), falling back to bounded realtime concurrency when batch mode is disabled or on partial item errors.
  - Enforces pre-call `BudgetGuard` ceilings and typed `StageFailure` reporting (INV-AC4, INV-AC6).

---

### 2.2 The 6-Stage Pipeline Lifecycle

```
[ INGESTING ] ──> [ FINGERPRINTING ] ──> [ CORRELATING ] ──> [ HITL_PENDING ] ──> [ EXTRACTING ] ──> [ EXPORTING ] ──> [ COMPLETED ]
                                                                     │
                                                             (User Approval)
```

#### Stage 1: Ingestion & EXIF Orientation (`PipelineState.INGESTING`)
- Discovers card images via `BaseSourceProvider` (`recipeboxer/sources/`):
  - `LocalSourceProvider` (`local`) — local filesystem directory scans or multipart uploads.
  - `GooglePhotosProvider` (`google_photos`) and `GoogleDriveProvider` (`google_drive`) — registered modular connectors (marked *Coming Soon* in the UI; S3/GCS was removed).
- Streams remote assets into `RemoteAssetCache` with SHA-256 validation; skips duplicates against baseline `.recipeboxer` archives.
- `scanner.py::validate_and_load_card()` verifies images with PIL, applies `ImageOps.exif_transpose()` so `ScannedCard` width/height always reflect upright orientation, extracts EXIF `CaptureMeta` (`capture.py`), and instantiates immutable `ScannedCard` records with `capture_meta` (`.capture` alias) and `natural_sort_index`.

#### Stage 2: Deterministic CV Preprocessing & Visual Fingerprinting (`PipelineState.FINGERPRINTING`)
- **Consistent EXIF Orientation Normalization**:
  - `ImageOps.exif_transpose()` is applied across `scanner.py`, `preprocessing.py`, `pixel_features.py`, and `physical_pairing.py`.
  - `normalize_exif_orientation_bytes()` (`preprocessing.py`) normalizes raw image bytes before multimodal LLM calls in `fingerprint.py` and `semantic.py` so model-predicted `CardRegion` bounding boxes align with upright pixel coordinates.
- **CV Preprocessing & Pixel Features** (`preprocessing.py`, `pixel_features.py`):
  - Deskewing (`deskew_card_image`), border auto-cropping (`crop_card_borders`), CLAHE contrast enhancement, CIE $L^*a^*b^*$ paper/ink clustering, and deterministic `ink_density` blank-card detection.
- **Visual Fingerprinting & Upfront OCR** (`fingerprint.py`, `prompts/fingerprint_v2.md`):
  - Checks `FingerprintCache` by SHA-256 key; on cache hits, re-attaches the current scan's `ScannedCard.capture_meta` onto `VisualFingerprint.capture` (`fingerprint.py`, `runner.py`, `orchestrator.py`).
  - On cache writes, strips transient per-run `capture` (`fp.model_copy(update={"capture": None})`) so cached fingerprints stay portable across runs.
  - Extracts layout, script, visible title(s), boundary lines, `full_transcript`, `ocr_confidence`, `content_category`, `contains_multiple_recipes`, and `proposed_regions` via realtime or `LLMClient.generate_batch()`.

#### Stage 3: Collection-Relative N-Part Sequence Correlation (`PipelineState.CORRELATING`)
Executed through the single canonical path `GroupingEngine.group()` (`recipeboxer/correlation/engine.py`):
- **Collection Background & Deck-IDF** (`background.py`): Fits `DeckBackground` empirical distributions across random pairs in the deck so identical stationery yields $\text{log\_lr} \approx 0.0$, and computes `deck_idf` token weights to prioritize rare shared ingredients over deck-wide staples.
- **Physical Evidence & Screening Recall** (`evidence.py`, `ranking.py`):
  - Grayscale-aware `paper_lab`: `is_grayscale_image_bytes()` switches to luminance-only $|L_a - L_b|$ when exactly one face is grayscale.
  - Ruled-front $\rightarrow$ unruled-back neutrality: `_compute_ruling_match()` returns `None` (neutral) rather than penalizing standard index cards ruled on only one side.
  - All-pairs text prefilter (`pre`) + `rank` model with adaptive $k \in [3, 12]$ ($p \ge 0.02$), EXIF-only `capture_gap` / `ScanOrderMode` neighbor retention, top lexical/continuation recall, and physical `show_through >= 0.12` pool/candidate recall.
- **Two-Tier `SetVerifier` with Multimodal Escalation** (`semantic.py`, `set_verify_v1.md`, `set_verify_v2.md`):
  - Text-first verification runs on clean upfront `full_transcript`s; automatically escalates to multimodal images (with `normalize_exif_orientation_bytes()` and `full_transcript` context) for low-OCR faces, terse backs/notes (`len(full_transcript) < 60` or lacking both ingredients and directions), or measurable ink bleed-through (`show_through >= 0.10`).
  - Strips neutral `"Anchor:"` / `"Candidate N:"` label prefixes, validates ellipsis-joined verbatim quotes, supports extension anchors (`set_verify_v2.md`), and passes prior-face `chain_context` for multi-card tails.
- **Guards, OOD Floor & Triage** (`guards.py`, `engine.py`):
  - Back-of-card / `continuation_or_note` faces are exempted from `is_nonrecipe()` so terse backs can link to their front cards.
  - When $\ge 20\%$ of cards are OOD, strict mode activates; if `link_ood` is absent, 1-to-1 quote-verified `SetVerifier` edges receive a conservative probability floor.
  - Unlinked singleton stubs with explicit `has_ingredients is False` and `has_directions is False` are flagged `LIKELY_REJECT`.
- **Multi-Recipe Continuation Chaining, `path_cover` & Pass-2 Rescue** (`content.py`, `linkmodel.py`, `optimizer.py`, `engine.py`):
  - `starts_with_incoming_continuation(fp)` and `node_costs` continuation metadata (`text_cut_off_start`, `contains_multiple_recipes`, `title_at_top`) allow incoming continuations to chain onto multi-recipe pages whose new title starts below the top margin.
  - Fitted `link`/`single`/`multi` logistic models (`calibration_default.json`) feed Hungarian `path_cover()` optimization, followed by chain-aware Pass-2 orphan rescue matching unclaimed fragments to tentative Pass-1 chains.

#### Stage 4: Human-in-the-Loop Barrier & Headless Auto-Split (`PipelineState.HITL_PENDING`)
- Pipeline transitions to `HITL_PENDING` and pauses via `await session.pause_for_hitl()` (`asyncio.Event` barrier, no locks held).
- Broadcasts `hitl_ready` over SSE. Operators verify chains, inspect `CandidateCompareModal`, split multi-recipe pages via `MultiRecipeSplitModal`, or triage `LIKELY_REJECT` cards. Submitting `POST /api/hitl/approve` sets `approval_event` and resumes execution.
- **Headless `--auto-approve` (`orchestrator.py::build_auto_approvals()`)**:
  - Routes `LIKELY_REJECT`/`REJECT` proposals to `unassigned_image_ids` instead of Stage 5 extraction.
  - Decomposes 2+ and 3+ page spreads per transition at every multi-recipe page, synthesizing a non-overlapping top-strip continuation region (`<card_id>_top_cont`) when a multi-recipe page starts mid-recipe above its first titled `CardRegion` (`ymin >= 0.08`), and emits separate scoped approvals for remaining unconsumed regions with `target_recipe_label`.

#### Stage 5: 7-Stage Structured Recipe Extraction (`PipelineState.EXTRACTING`)
Executed by `ExtractionPipeline` (`recipeboxer/extraction/pipeline.py`, supporting both `run()` and `run_batch()`):
1. **Prepare (`image_prep.py`)**: Crops `CardRegion` bboxes, normalizes orientation/skew, applies CLAHE on damaged scans, resizes to profile cap (`1280` / `1600` / `2000` px).
2. **Transcribe (`transcribe.py`)**: Reuses clean Stage 2 `full_transcript` (`ocr_confidence >= 0.80`, no `[illegible]` markers) when eligible; otherwise runs modality-routed prompts (`transcribe_*_v1.md`) in realtime or batch.
3. **Structure (`structure.py`)**: Produces Schema v2 `Recipe` (`RecipeSchema` alias) via `structure_v1.md`; `_postprocess_recipe()` strips leaked `(from directions...)` suffixes from `original_text` / `item` and nullifies fabricated quantity strings.
4. **Repair (`repair.py`)**: Up to 2 schema-validation repair rounds (`repair_v1.md`) plus `generate_with_empty_retry` for transient empty responses.
5. **Ground (`grounding.py`)**: Fuzzy CER alignment ($\le 0.25$) against verbatim transcripts; flags unsupported lines with `GROUNDING_UNSUPPORTED`.
6. **Normalize (`normalize.py` + Antigravity skills `vintage_handwriting_ocr`, `print_clipping_extractor`)**: Writes exclusively to `normalized_*` fields (never altering `original_text`), normalizing Unicode fractions, `#` $\rightarrow$ `lb`, `1. lb.` / `<qty>-<unit>`, `tea` $\rightarrow$ `tsp`, `T. B. P.` $\rightarrow$ `tbsp`, ditto `"` chains, `NON_UNIT_WORDS` sanitization, leading `pinch`/`dash` preservation, and advertisement noise. `Recipe.to_scoring_dict()` surfaces normalized quantities and units.
7. **Consistency (`consistency.py`)**: Independent secondary read on `best` or flagged extractions (batchable via `run_batch()`).

#### Stage 6: Multi-Format Archival Export (`PipelineState.EXPORTING` $\rightarrow$ `PipelineState.COMPLETED`)
Serializes Schema v2 `Recipe` objects via `recipeboxer/exporter/` (with curation presets in `curation.py` and region cropping / PDF XObject deduplication in `image_utils.py`):
1. **Plan To Eat RFC 4180 CSV** (`plan_to_eat.py`)
2. **Schema.org Recipe JSON-LD** (`json_ld.py`)
3. **Google Docs Archival Exporter** (`google_docs.py` — Coming Soon in UI)
4. **Offline OpenXML DOCX** (`docx_export.py`)
5. **Printable PDF Cookbook** (`pdf_export.py`)
6. **Obsidian / Markdown** (`markdown_export.py` — `source_regions` + shared wikilinks)
7. **Cooklang** (`cooklang.py`)
8. **Paprika Recipe Manager** (`paprika.py`)
9. **Raw JSON** (`json_export.py`)

---

### 2.3 Dual SQLite WAL Persistence Architecture

```
                          STORAGE LAYER
                                │
         ┌──────────────────────┴──────────────────────┐
         ▼                                             ▼
  FingerprintCache & RemoteAssetCache           SessionStore
  (Content-Addressable Cache)                   (Relational State Engine)
  • Key: sha256_hash (TEXT PK)                  • sessions
  • Stores: VisualFingerprint JSON              • session_cards
    (transient capture stripped on write)       • session_proposals
  • Thread-safe RLock + WAL (busy 30000ms)      • session_recipes
  • Zero LLM cost on duplicate scans            • batch_jobs (Batch API tracking)
```

#### Connection PRAGMA Configuration
Both storage engines execute WAL + locking PRAGMAs (`cache.py` uses `busy_timeout = 30000` and `cache_size = -64000`; `session_store.py` uses `busy_timeout = 5000`):
```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;   -- 30000 in FingerprintCache / RemoteAssetCache
PRAGMA foreign_keys = ON;
PRAGMA temp_store = MEMORY;
```

#### Core Tables
- **`FingerprintCache` (`recipeboxer/storage/cache.py`)**: `fingerprints(sha256_hash PK, card_id, image_path, role, json_data, extracted_at)`, `schema_meta`, plus `RemoteAssetCache` (`remote_assets`).
- **`SessionStore` (`recipeboxer/storage/session_store.py`)**: `sessions`, `session_cards`, `session_proposals(session_id, proposal_id, ordered_card_ids, json_data)`, `session_recipes`, and `batch_jobs(job_name PK, session_id, stage, model, state, request_ids_json, ...)` for crash-safe Gemini Batch API resumption.

---

### 2.4 Correlation & Global Optimization Summary

RecipeBoxer's correlation architecture (`recipeboxer/correlation/`) is designed for **homogeneous recipe collections** (dozens or hundreds of cards on identical index-card stock in the same handwriting):

- **Collection-Relative Likelihood Ratios (`background.py`, `evidence.py`)**: Rather than static global weights, `DeckBackground.fit()` estimates empirical null distributions over random pairs in the current deck so shared stationery yields $\text{log\_lr} \approx 0.0$ while rare physical matches (distinct paper stock, mirrored stains, `show_through`, `mirrored_wear`, `outline` via `outline_match_score()` in `vision/physical_pairing.py`) receive strong positive log-likelihood ratios. `vision/heuristics.py` supplies supporting CIELAB color conversions (`rgb_to_lab`, `hex_to_lab`).
- **Content Continuity & Deck-IDF (`content.py`, `evidence.py`)**: Combines `deck_idf`-weighted ingredient cross-references (`content_xref`), dangling-sentence syntax continuity, sequential step numbering, `completeness_prior()`, and `starts_with_incoming_continuation()` for multi-recipe pages.
- **Screening, Verification & Calibration (`ranking.py`, `semantic.py`, `guards.py`, `linkmodel.py`)**:
  - `pre` & `rank` logistic models + lexical/`show_through >= 0.12` recall prune pairs to $O(N \cdot k)$ ($k \in [3, 12]$).
  - `SetVerifier` verifies primary (`set_verify_v1.md`) and extension (`set_verify_v2.md`) anchor sets with verbatim quote checking and multimodal escalation.
  - Domain support guards, conservative link gates (`GATE_CAP = 0.02`), and fitted `link`/`single`/`multi`/`recipe` models (`calibration_default.json`) produce calibrated edge and proposal probabilities.
- **Global Path Cover (`optimizer.py::path_cover`)**: Solves minimum-cost path cover via Hungarian matching on $-\log(p_{\text{link}})$ with completeness priors and `node_costs` continuation metadata, yielding ordered $N$-part sequences ("Part 1 ... Part N").

---

### 2.5 FastAPI REST Endpoints & Server-Sent Events (SSE) Protocol

#### REST API Route Inventory (`recipeboxer/api/routes.py`, `recipeboxer/api/settings_routes.py`)

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/pipeline/start` | Initialize session in SQLite and launch background pipeline task (`--batch` / profile / source options). |
| `POST` | `/api/cards/upload` | Multipart image upload, PIL/EXIF validation, and SQLite persistence. |
| `GET` | `/api/status` | Real-time `PipelineStatus` with progress counters, failures, and token/cost telemetry. |
| `GET` | `/api/events` | SSE stream (`state_change`, `progress`, `spend`, `hitl_ready`, `recipe_extracted`, `completed`, `failed`, `cancelled`, `: ping`). |
| `GET` | `/api/cards/{id}/image` | Traversal-safe card image streaming (`VALID_IMAGE_EXTENSIONS`, `Cache-Control: public, max-age=86400`). |
| `GET` / `DELETE` / `POST` | `/api/sessions`, `/api/sessions/{id}`, `/api/sessions/{id}/resume` | Session listing, inspection, deletion, and SQLite rehydration. |
| `GET` / `POST` | `/api/hitl/pending`, `/api/hitl/candidates`, `/api/hitl/approve` | Pending proposals, ranked candidate drawer with feature evidence, and approval submission unblocking Stage 4. |
| `GET` / `PUT` / `DELETE` | `/api/recipes`, `/api/recipes/{id}` | Recipe retrieval, live Schema v2 editing, and deletion. |
| `GET` / `POST` | `/api/export/{csv,json-ld,json,docx,pdf,markdown,cooklang,paprika,google-docs}` | Multi-format recipe exports with optional curation payload. |
| `GET` / `POST` | `/api/project/*` | `.recipeboxer` archive export, import, and SHA-256 deduplicated merge. |
| `GET` / `PUT` / `POST` / `DELETE` | `/api/settings`, `/api/settings/api-key`, `/api/settings/estimate`, `/api/settings/privacy-notice` | Quality profiles, model overrides, spend caps, API key validation, pre-run cost estimates, and privacy guidance. |

#### Ingestion Concurrency Modes (`recipeboxer/ingestion/runner.py`)
- **`IngestionMode.PARALLEL`**: Bounded concurrency via `asyncio.Semaphore(max_concurrency)` ($1 \le \text{concurrency} \le 50$, default 5).
- **`IngestionMode.SLOW_BATCH`**: Processes fixed-size chunks with interruptible inter-chunk sleeps (`asyncio.wait_for(cancel_token.wait_cancelled(), timeout=interval)`). **Invariant**: Never sleeps after the final chunk.

---

## 3. Frontend Architecture (React 18+ TypeScript SPA)

The frontend Single Page Application is located in `frontend/` and built with React 18, TypeScript, Tailwind CSS, Lucide icons, and Vite.

```
frontend/src/
├── App.tsx                     # Root application container, view switcher & SSE listener
├── main.tsx                    # React DOM entry point
├── context/
│   └── ThemeContext.tsx        # Light/Dark/System theme state & DOM synchronization
├── hooks/
│   ├── useSSE.ts               # SSE client with exponential backoff auto-reconnect
│   ├── useKeyboard.ts          # Input-trapped global keyboard shortcuts
│   ├── useImageViewer.ts       # Pan, zoom (0.25x-5x), 90° rotation, and CSS filter controls
│   ├── useRecipeForm.ts        # Form validation, dirty tracking, and step/ingredient mutations
│   └── useTheme.ts             # Theme context consumer hook
├── pages/
│   ├── IngestionPage.tsx       # Directory launcher, drag-and-drop dropzone, batch/throttle controls
│   ├── HitlReviewPage.tsx      # Rapid HITL review workspace wrapper
│   ├── RecipeReviewPage.tsx    # Split-screen card viewer and editable recipe form
│   └── ExportPage.tsx          # Multi-format export dialog with curation toolbar & previews
├── components/
│   ├── layout/                 # Header, Navigation tabs, telemetry StatusBar
│   ├── ingestion/              # SessionLauncher, SourceSelector, Dropzone, ConfigPanel, ProgressDashboard
│   ├── hitl/                   # HitlWorkspace, RapidQueueCard, CandidateDrawer, CandidateCompareModal, MultiCardGrouping, MultiRecipeSplitModal
│   ├── viewer/                 # CardViewerCanvas, VisualToolbar, FilterControls
│   ├── recipe/                 # RecipeEditorView, RecipeForm, Legibility indicators, TagManager
│   ├── export/                 # ExportDialog, CurationToolbar, CsvPreview, JsonLdPreview, RawJsonPreview
│   ├── tutorial/               # 6-step TutorialOverlay & tutorialSteps
│   └── common/                 # Button, Badge, HotkeyBadge, Modal, Slider, ThemeToggle
└── utils/
    ├── api.ts                  # Fetch API wrapper for all REST endpoints
    ├── exportPlanToEat.ts      # Client-side RFC 4180 CSV generator and blob downloader
    ├── exportJsonLd.ts         # Client-side Schema.org JSON-LD generator
    └── formatters.ts           # Time (ISO 8601), score, and date formatting helpers
```

### 3.1 Vite Build & Static Asset Mounting Contract
Vite compiles directly into the gitignored `recipeboxer/api/static/` directory (built on demand by `setup.*`/`build.*`, or `cd frontend && npm run build`). FastAPI mounts `/assets` to `recipeboxer/api/static/assets/`, serves `index.html` for SPA routes, returns `FALLBACK_SPA_HTML` if unbuilt, and strictly guards `/api` and `/api/*` with a JSON `404 Not Found`.

### 3.2 Custom Hooks & Key Workspaces
- **`useSSE`**: Connects to `/api/events?session_id=<id>`, auto-navigates on `HITL_PENDING`, reconnects with exponential backoff (`1000ms` $\rightarrow$ `10000ms`).
- **`useKeyboard`**: Global HITL shortcuts (`Space`/`Enter`, `S`, `B`, `X`, `M`/`Tab`, `Escape`) with mandatory input focus trapping (`INPUT`, `TEXTAREA`, `SELECT`, `isContentEditable`).
- **`useImageViewer`**: Pan, zoom ($0.25\times$–$5.0\times$), stepped $90^\circ$ rotation, brightness/contrast/invert CSS filters, and dual-card linked zoom.
- **`useRecipeForm`** & **`useTheme`**: Dirty-tracked Schema v2 recipe editing with legibility badges (`UNCERTAIN`, `ILLEGIBLE`, `MODEL_DISAGREEMENT`, `GROUNDING_UNSUPPORTED`) and light/dark/system theme persistence.

---

## 4. Black-Box Evaluation & Curation Harness (`evals/`)

Evaluation tooling lives strictly outside `recipeboxer/` in top-level `evals/` (enforced by INV-AC1 and `tests/anticheat/test_static_invariants.py`; see [`../docs/EVALS.md`](../docs/EVALS.md)):

- **Black-Box Subprocess Runner (`evals/harness/run.py`, `sut_boot.py`)**: Copies deck images under randomized opaque 12-hex filenames into an isolated temp directory, scrubs environment variables and `HOME`/`TMPDIR`/`XDG_*` into a private SUT sandbox, installs a runtime `sys.addaudithook` (exiting code 86 on `CHEAT_DETECTED`), and runs `recipeboxer analyze --auto-approve` (optionally with `--batch`).
- **Standalone Scorer & Encrypted Vault (`evals/score.py`, `evals/vault.py`)**: Decrypts `age`-encrypted T1–T4 ground truth strictly post-run using an external identity (`RB_EVAL_AGE_KEY_FILE`), computes grouping metrics (B-Cubed F1, ARI, Kendall $\tau$, false merge/split, distractor rejection), extraction metrics (matched-only and e2e CER/F1, qty/unit exact), and honest calibration (`ece_all` + `confidence_coverage`).
- **Eval Curation Studio (`python -m evals.curation_studio`)**: Local web app with **Spot-Check Reviewer** (inline Structured GT editor), **Final Output Review vs GT**, **Eval Set Builder**, and CLI/URL deep-links (`--tab`, `--run`, `--tier`, `--deck`, `--mode`, `--filter`, `--item`, `--session`, `--open`).
- **Calibration Fitter (`evals/calibration_fit.py`)**: Fits `calibration_default.json` on synthetic / T0 data only (strictly forbidding T1–T4 and `evals/vault/`), with a `min_feature_std=0.03` guard in `fit_recipe_model_with_cv()` to zero out near-constant columns during CV fitting.
- **Standalone Synthetic Generator (`cardforge/`)**: Separate package for procedural card generation (declares `fonttools>=4.40.0`).

---

## 5. System Summary

- **Test Suite Layout**: **151 backend pytest test files** under `tests/` (including `tests/anticheat/`, `tests/e2e/`, and Phase 2–4 suites), **35 frontend Vitest test files** under `frontend/tests/`, and **5 CardForge test files** under `cardforge/tests/`.
- **Supported Export Formats**: 9 formats (Plan To Eat CSV, Schema.org JSON-LD, Google Docs [Coming Soon in UI], DOCX, PDF, Obsidian Markdown, Cooklang, Paprika, Raw JSON) plus `.recipeboxer` project archives.
- **Registered Source Providers**: 3 providers (`local`, `google_photos` [Coming Soon in UI], `google_drive` [Coming Soon in UI]).
- **Embedded Static Bundle**: Compiled on demand into `recipeboxer/api/static/` for zero-dependency standalone execution.
