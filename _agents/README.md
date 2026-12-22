# RecipeBoxer Agent Onboarding & Context Index

Welcome to the **RecipeBoxer** developer and AI agent guidance repository. This directory (`_agents/`) provides authoritative, comprehensive documentation on system architecture, non-negotiable invariants, testing standards, and extension mechanisms for both autonomous AI agents and human software engineers.

---

## Mission & System Overview

**RecipeBoxer** is an intelligent recipe card digitization and Human-in-the-Loop (HITL) correlation platform designed to convert physical, vintage, handwritten, and multi-sided recipe card collections into structured digital recipes and heirloom exports.

The platform combines:
1. **Capture, EXIF Orientation & Visual Fingerprinting (Upfront OCR)**: Consistent upright orientation normalization (`ImageOps.exif_transpose()` across `scanner.py`, `preprocessing.py`, `pixel_features.py`, and `physical_pairing.py`, plus `normalize_exif_orientation_bytes()` in `fingerprint.py` and `semantic.py`), EXIF `ScannedCard.capture_meta` → `VisualFingerprint.capture` wiring (preserved across cache hits and stripped on `FingerprintCache` writes), physical substrate analysis (CIELAB color, ruling, ink medium, `ink_density` blank detection, stain bleed-through), and upfront `full_transcript`, `content_category`, and `contains_multiple_recipes` flagging using Gemini 4 Hydrogen (`gemini-4-hydrogen`, or `gemini-3.5-flash-lite` in `economy`). See [`../CAPTURING.md`](../CAPTURING.md) for phone/scanner capture and photo-transfer guidance.
2. **Collection-Relative N-Part Sequence Correlation (`GroupingEngine`)**: `DeckBackground` collection-relative likelihood ratios and deck-IDF token weighting (`deck_idf`), grayscale-aware `paper_lab` and ruled-front→unruled-back neutrality (`evidence.py`), lexical and physical `show_through >= 0.12` screening recall (`ranking.py`), two-tier text-first `SetVerifier` with quote normalization/ellipsis support and multimodal escalation for terse backs/notes and bleed-through (`>= 0.10`), domain/non-recipe guards (back-note exemption from `is_nonrecipe`, OOD 1-to-1 quote-verified floor when `link_ood` is absent, explicit-`False` singleton stub → `LIKELY_REJECT`), multi-recipe continuation chaining (`starts_with_incoming_continuation`, `node_costs` continuation metadata), global Hungarian `path_cover` chaining ($N \ge 1$), and chain-aware Pass-2 orphan rescue.
3. **Asynchronous HITL Review Pipeline & Headless Triage**: A non-blocking cooperative async barrier where ambiguous card sequences pause for human verification, side-by-side zoomable `CandidateCompareModal`, default-filtered candidate selection with auto-detach, `MultiRecipeSplitModal` (`CardRegion` cropping), sequence reordering ("Part 1 ... N"), or `LIKELY_REJECT` triage. Headless `--auto-approve` (`build_auto_approvals()`) skips `LIKELY_REJECT` cards and performs per-transition 2+ / 3+ page spread auto-splitting with top-strip continuation synthesis.
4. **7-Stage Structured Extraction & Batch API**: `ExtractionPipeline` (`prepare` → `transcribe` → `structure` → `repair` → `ground` → `normalize` → `consistency`) producing Schema v2 `Recipe` (`RecipeSchema` alias) objects with clean upfront transcript reuse (`ocr_confidence >= 0.80`), `(from directions)` stripping (`structure.py`), archaic unit & ditto normalization (`#` → `lb`, `1. lb.`, `tea`, `T. B. P.`, `NON_UNIT_WORDS`), `Recipe.to_scoring_dict()` normalized qty/unit output, and opt-in `LLMClient.generate_batch()` / `GeminiBatchRunner` (`--batch`) for a 50% discount across Stages 2, 3, and 5 (`FINGERPRINT`, `SET_VERIFY`, `TRANSCRIBE`, `STRUCTURE`, and flagged `CONSISTENCY`), tracked per call via `is_batch` in `ledger.json`.
5. **Multi-Format Exporters**: 9 formats (Plan To Eat RFC 4180 CSV, Schema.org JSON-LD, Heirloom DOCX, Printable PDF with XObject deduplication, Google Docs [Coming Soon in UI], Obsidian Markdown with `source_regions` + shared wikilinks, Cooklang, Paprika, Raw JSON) with cropped multi-recipe regions and portable `.recipeboxer` project archives.
6. **Embedded React 18+ TypeScript SPA**: A modern single-page application built on demand (`setup.*`/`build.*`, gitignored `recipeboxer/api/static/`) with Vite and Tailwind CSS, featuring real-time Server-Sent Events (SSE), split-screen recipe editing with legibility indicators, and static distribution directly inside FastAPI.

---

## Core Documentation Index

| Document | Purpose & Key Topics |
|---|---|
| [**`ARCHITECTURE.md`**](ARCHITECTURE.md) | **System Architecture & Deep Dive**: Google Antigravity SDK orchestrator (`RecipeBoxerAgent`, `PipelineSession`), 6-stage lifecycle, dual SQLite WAL persistence (`FingerprintCache`, `SessionStore` incl. `batch_jobs`), `GroupingEngine` & 7-stage `ExtractionPipeline`, FastAPI REST + SSE protocol, React 18+ SPA architecture, custom hooks, and component hierarchy. |
| [**`INVARIANTS.md`**](INVARIANTS.md) | **Non-Negotiable Guardrails**: SQLite WAL concurrency & `threading.RLock()` (INV-1), Plan To Eat RFC 4180 CSV escaping (INV-2), HITL async barrier & focus trapping (INV-3), Vite SPA static contract (INV-4), secure image streaming (INV-5), ingestion throttling (INV-6), Schema.org JSON-LD (INV-7), GPLv3-compatible licenses (INV-8), `.recipeboxer` archive integrity & ZipSlip defense (INV-9), and Anti-Cheat Invariants (INV-AC1..INV-AC6). |
| [**`TESTING_GUIDELINES.md`**](TESTING_GUIDELINES.md) | **Testing Standards & QA**: Multi-tier testing architecture, non-cheating test rules (Offline vs. Live vs. Score), `tests/anticheat/`, Phase 2–4 test suites, `cardforge` `fonttools` `.venv` setup, Vitest frontend suites, and black-box eval / Eval Curation Studio commands. |
| [**`EXTENDING_RECIPEBOXER.md`**](EXTENDING_RECIPEBOXER.md) | **Developer Extension Playbooks**: Up-to-date playbooks for adding `BaseSourceProvider` connectors, customizing `LLMClient` / versioned prompts / Batch API / `GroupingEngine`, implementing Schema v2 `Recipe` exporters, and working with `evals.curation_studio` & `evals/calibration_fit.py`. |
| [**`../docs/ARCHITECTURE.md`**](../docs/ARCHITECTURE.md) | **Pipeline & ML Deep Dive**: End-to-end Mermaid pipeline, `LLMClient` retry & budget enforcement, homogeneous-collection design, UP3/UP4/Phase 3–4 grouping internals, Schema v2 extraction, and prompt registry. |
| [**`../docs/EVALS.md`**](../docs/EVALS.md) | **Honest Evaluation Framework**: Corpus tiers (T0–T4, archived T3A), black-box subprocess harness & audit hook, `age`-encrypted GT vault, scoring metrics (`ece_all`, matched vs. e2e), Eval Curation Studio, and verified model pricing. |
| [**`../CAPTURING.md`**](../CAPTURING.md) | **Card Capture & Photo Transfer Guide**: Practical photography, scanning, EXIF preservation, and OS-specific (macOS, Windows, Linux) phone transfer instructions for real family card collections. |
| [**`remediation/REMEDIATION_PLAN.md`**](remediation/REMEDIATION_PLAN.md) | **Evaluation Remediation Plan (v2)**: Historical phased plan that eliminated eval cheats, established the encrypted ground-truth vault, enforced INV-AC1..AC6, and delivered Gate A/B benchmarks. |
| [**`../docs/ROADMAP.md`**](../docs/ROADMAP.md) | **Canonical Milestone Roadmap**: Single canonical roadmap tracking completed milestones (M1–M16, eval remediation, Phases 1–3), Gate B certification, and prioritized backlog. |
| [**`../README.md`**](../README.md) | **Repository Root Overview**: User-facing project summary, prerequisites, CLI usage, `--batch` mode, environment variables, and quick-start instructions. |

---

## Repository Directory Map

```
.
├── pyproject.toml              # Python PEP 517/621 package metadata, dependencies & pytest config
├── recipeboxer.spec            # PyInstaller standalone binary packaging specification
├── setup.sh / setup.ps1 / .bat # Cross-platform environment bootstrap scripts
├── run.sh / run.ps1 / .bat     # Cross-platform application launch scripts
├── build.sh / build.ps1        # Cross-platform production build and packaging scripts
├── test.sh / test.ps1          # Cross-platform automated test runners
├── README.md                   # User-facing project overview and quick start
├── CAPTURING.md                # Physical card photography, scanning, and OS photo transfer guide
├── ROADMAP.md                  # Pointer redirecting to docs/ROADMAP.md
├── SCRIPTS.md                  # Comprehensive script usage and troubleshooting guide
├── _agents/                    # Authoritative AI agent & contributor guidance directory
│   ├── README.md               # This index and onboarding guide
│   ├── ARCHITECTURE.md         # Full backend & frontend architectural breakdown
│   ├── INVARIANTS.md           # Critical system invariants and guardrails (INV-1..9, INV-AC1..6)
│   ├── TESTING_GUIDELINES.md   # Testing standards, non-cheating tests, pytest, Vitest & eval guides
│   ├── EXTENDING_RECIPEBOXER.md# Playbooks for source providers, LLM/Batch/Grouping, exporters & evals
│   └── remediation/            # Historical evaluation remediation plan and work packages
├── docs/                       # Canonical technical & user documentation
│   ├── ARCHITECTURE.md         # End-to-end ML/pipeline specification
│   ├── EVALS.md                # Black-box evaluation framework, metrics, vault & pricing
│   ├── ROADMAP.md              # Canonical milestone roadmap and backlog
│   ├── CI.md / TEST_INFRA.md   # CI two-workflow split and test infrastructure
│   └── USER_GUIDE.md           # End-user guide and cost/privacy setup
├── recipeboxer/                # Core Python backend package (strictly isolated from tests/ & evals/)
│   ├── __init__.py             # Package version (__version__ = "0.1.0")
│   ├── cli.py / headless.py    # CLI entrypoint (`analyze` / web server) and headless runner
│   ├── config.py               # Pydantic Settings V2, model defaults (`gemini-4-hydrogen`/`neon`), profiles
│   ├── agent/                  # Orchestrator (`RecipeBoxerAgent`, `build_auto_approvals`), session, domain skills
│   ├── ai/                     # `LLMClient`, `GenAIClient`, `GeminiBatchRunner` (`batch.py`), `CostLedger`, `PriceTable`
│   ├── models/                 # Domain schemas (`VisualFingerprint`, Schema v2 `Recipe`/`RecipeSchema`, `StageFailure`, `CardRegion`)
│   ├── storage/                # SQLite WAL stores (`FingerprintCache`, `RemoteAssetCache`, `SessionStore`, `archive.py`)
│   ├── sources/                # `BaseSourceProvider` & registry (`local`, `google_photos`, `google_drive`)
│   ├── vision/                 # `fingerprint.py`, `preprocessing.py`, `pixel_features.py`, `physical_pairing.py`, `ocr.py`, `router.py`
│   ├── ingestion/              # `scanner.py` (`ScannedCard`, EXIF transpose), `capture.py`, `runner.py`
│   ├── correlation/            # `GroupingEngine`, `DeckBackground`, `evidence.py`, `ranking.py`, `semantic.py`, `guards.py`, `content.py`, `linkmodel.py`, `optimizer.py`
│   ├── extraction/             # 7-stage `ExtractionPipeline` (`image_prep`, `transcribe`, `structure`, `repair`, `grounding`, `normalize`, `consistency`)
│   ├── prompts/                # SHA-256-versioned Markdown prompts (`fingerprint_v2.md`, `set_verify_v1/v2.md`, `structure_v1.md`, etc.)
│   ├── exporter/               # 9 recipe exporters + `curation.py` + `image_utils.py` (region cropping, PDF XObject dedup)
│   └── api/                    # FastAPI REST routes (`routes.py`, `settings_routes.py`), SSE events, and SPA static hosting
│       └── static/             # Gitignored Vite build output (built on demand by setup.*/build.*)
├── evals/                      # Black-box evaluation harness, encrypted GT vault & tooling (never imported by recipeboxer/)
│   ├── harness/                # Subprocess runner (`run.py`), obfuscation, runtime audit hook (`sut_boot.py`)
│   ├── score.py / scoring/     # Standalone scorer & Hungarian matcher
│   ├── calibration_fit.py      # Offline calibration fitter (`min_feature_std=0.03` guard; forbids T1–T4/vault)
│   ├── curation_studio/        # Local Eval Curation Studio web UI (Spot-Check, Final Output Review, Eval Set Builder)
│   ├── curation_t3/            # Modern T3 drafting, memorization probe & spot-check scripts
│   └── vault/                  # `age`-encrypted ground truth archives and recipient public keys
├── cardforge/                  # Standalone synthetic card generator package (declares `fonttools>=4.40.0`)
├── frontend/                   # React 18+ TypeScript SPA source
│   ├── package.json            # NPM dependencies (React 18, TypeScript, Tailwind, Lucide, Vitest)
│   ├── vite.config.ts          # Vite build config with outDir: recipeboxer/api/static
│   ├── src/                    # App, pages, components, hooks (`useSSE`, `useKeyboard`, `useImageViewer`, etc.), utils, types
│   └── tests/                  # Vitest frontend unit and component test suites (35 test files)
└── tests/                      # Python pytest test suites (151 test files)
    ├── conftest.py             # Test harness, fixtures, offline LLM simulators, synthetic decks
    ├── anticheat/              # Static AST invariants (`test_static_invariants.py`), canaries, RT3 sandbox canaries
    ├── test_e2e_4tier_suite.py # 4-tier integration suite covering core project features
    ├── test_tier5_adversarial_coverage.py # Adversarial stress, concurrency, and fuzzing tests
    └── e2e/                    # End-to-end integration and pipeline lifecycle tests
```

---

## Getting Started: Daily Agent Commands

### 1. Environment Bootstrap
```bash
# POSIX (macOS / Linux)
./setup.sh

# Windows PowerShell
.\setup.ps1
```

### 2. Running Automated Tests
```bash
# Run all Python backend tests (151 test files)
./test.sh

# Run anti-cheat static invariants and canary suites
./test.sh tests/anticheat/ -v

# Run all Frontend Vitest tests (35 test files)
cd frontend && npm test -- --run

# Run both in sequence
./test.sh && cd frontend && npm test -- --run
```

### 3. Launching the Local Application Server or Eval Curation Studio
```bash
# Start FastAPI backend and serve static SPA on http://127.0.0.1:8000
./run.sh

# Start backend in development mode with auto-reload
recipeboxer --reload --host 127.0.0.1 --port 8000

# Launch local Eval Curation Studio (requires age identity outside repo for vault tiers)
python -m evals.curation_studio --open
```

### 4. Compiling Frontend Assets for Production
```bash
# Builds React SPA directly into recipeboxer/api/static/
cd frontend && npm run build
```

---

## Agent Rules of Engagement

When operating in this codebase as an autonomous AI agent or contributor, you must strictly observe the following rules:

1. **Integrity Mandate — Zero Hardcoding**:
   - All code modifications must implement genuine business logic.
   - Never fabricate test results, mock outputs within production code paths, or bypass validation checks.
   - Offline tests must use dedicated test doubles (`ScriptedLLMClient` or `MockGeminiClient` from `tests/conftest.py`) keyed strictly by call order or explicit test maps, never hardcoded bypasses in `recipeboxer/`.

2. **Regression Gate — 100% Pass Rate**:
   - Keep all Python pytest (`./test.sh`) and Frontend Vitest (`cd frontend && npm test -- --run`) suites passing at 100%.
   - Zero test failures or regressions are permitted. After every code modification, run the relevant backend/frontend suites (plus `tests/anticheat/test_static_invariants.py`) and ensure `npm run build` succeeds.

3. **Respect System Invariants**:
   - Read and adhere to [**`_agents/INVARIANTS.md`**](INVARIANTS.md) before modifying storage, API routing, CSV serialization, HITL barrier synchronization, evaluation code, or frontend event handling.

4. **Minimal Change Principle**:
   - Modify only the files strictly required for your assignment.
   - Do not perform unrelated refactoring or rewrite untouched logic.
   - Always inspect files prior to making edits.

5. **Roadmap Discipline**:
   - When completing features or milestones, update [**`docs/ROADMAP.md`**](../docs/ROADMAP.md) following the status tagging conventions (`[x] Completed`, `[~] In Progress`, `[ ] Planned`).
