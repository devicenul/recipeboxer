# RecipeBoxer Agent Onboarding & Context Index

Welcome to the **RecipeBoxer** developer and AI agent guidance repository. This directory (`_agents/`) provides authoritative, comprehensive documentation on system architecture, non-negotiable invariants, testing standards, and extension mechanisms for both autonomous AI agents and human software engineers.

---

## Mission & System Overview

**RecipeBoxer** is an intelligent recipe card digitization and Human-in-the-Loop (HITL) correlation platform designed to convert physical, vintage, handwritten, and multi-sided recipe card collections into structured digital recipes and Plan To Eat CSV exports.

The platform combines:
1. **Multi-Modal Visual Fingerprinting & Upfront OCR**: Physical substrate analysis (CIELAB color, ruling patterns, card stock, ink medium, `ink_density` blank detection, stain bleed-through) plus full-face `full_transcript`, `content_category`, and `contains_multiple_recipes` flagging using Gemini 4 Hydrogen (`gemini-4-hydrogen`, or `gemini-3.5-flash-lite` in `economy`).
2. **Open-Ended N-Part Sequence Correlation**: Fast physical heuristic screening ($\Delta E$ color distance, EXIF-only `capture_gap`, `ScanOrderMode` neighbor guarantees, ruling, horizontally mirrored stain bleed-through) followed by full-text `content_xref` / `step_continuity`, two-tier text-first `SetVerifier` with multimodal escalation, `is_likely_reject()` gating (`LIKELY_REJECT`), and maximal DAG `path_cover` chaining ($N \ge 1$).
3. **Asynchronous HITL Review Pipeline**: A non-blocking cooperative async barrier where ambiguous card sequences pause for human verification, side-by-side zoomable `CandidateCompareModal`, default-filtered candidate selection with auto-detach, `MultiRecipeSplitModal` (`CardRegion` cropping), sequence reordering ("Part 1 ... N"), or `LIKELY_REJECT` triage.
4. **Structured Recipe Transcription & Batch API**: Multimodal transcription (reusing clean upfront transcripts with `ocr_confidence >= 0.80` when eligible) into validated Pydantic `RecipeSchema` objects, headless `--auto-approve` triage (`LIKELY_REJECT` skip + multi-recipe `build_auto_approvals` auto-split), plus opt-in `GeminiBatchRunner` (`--batch`) for a 50% discount on Stage 2/3/5 batch calls (`FINGERPRINT`, `SET_VERIFY`, `TRANSCRIBE`, `STRUCTURE`, and flagged `CONSISTENCY`), tracked per call via `is_batch` in `ledger.json`.
5. **Multi-Format Exporters**: 9 formats (Plan To Eat RFC 4180 CSV, Schema.org JSON-LD, Heirloom DOCX, Printable PDF with XObject deduplication, Google Docs, Obsidian Markdown with `source_regions` + shared wikilinks, Cooklang, Paprika, Raw JSON) with cropped multi-recipe regions and `.recipeboxer` project archives.
6. **Embedded React 18+ TypeScript SPA**: A modern single-page application built on demand (`setup.*`/`build.*`, gitignored `recipeboxer/api/static/`) with Vite and Tailwind CSS, featuring real-time Server-Sent Events (SSE), split-screen recipe editing, and static distribution directly inside FastAPI.

---

## Core Documentation Index

| Document | Purpose & Key Topics |
|---|---|
| [**`ARCHITECTURE.md`**](ARCHITECTURE.md) | **System Architecture & Deep Dive**: Google Antigravity SDK orchestrator (`RecipeBoxerAgent`, `PipelineSession`), 6-stage lifecycle, dual SQLite WAL cache (`FingerprintCache` & `SessionStore`), 2-stage correlation engine mathematics, FastAPI REST + SSE protocol, React 18+ SPA architecture, custom hooks (`useSSE`, `useKeyboard`, `useImageViewer`, `useRecipeForm`, `useTheme`), and component hierarchy. |
| [**`INVARIANTS.md`**](INVARIANTS.md) | **Non-Negotiable Guardrails**: SQLite WAL concurrency & `threading.RLock()`, Plan To Eat RFC 4180 CSV escaping (9 columns, CRLF `\r\n`, `""` quoting), HITL async barrier semantics, keyboard focus trapping, Vite SPA static asset path contracts (`recipeboxer/api/static`), secure card image streaming, and ingestion throttling invariants. |
| [**`TESTING_GUIDELINES.md`**](TESTING_GUIDELINES.md) | **Testing Standards & QA**: The 4-tier testing architecture (Tier 1 Feature Coverage, Tier 2 Boundary Cases, Tier 3 Pairwise Combinations, Tier 4 Real-World Scenarios) + Tier 5 Adversarial Hardening. Pytest test suites, core fixtures (`MockGeminiClient`, `synthetic_card_deck`), Vitest frontend test suites, setup mocks, and test execution commands. |
| [**`EXTENDING_RECIPEBOXER.md`**](EXTENDING_RECIPEBOXER.md) | **Developer Extension Playbooks**: Step-by-step guides with complete code examples for adding external source providers (Google Photos, S3), implementing custom prompt branches / LLM customization, and creating new export format serializers (Markdown, Cooklang). |
| [**`remediation/REMEDIATION_PLAN.md`**](remediation/REMEDIATION_PLAN.md) | **Evaluation Remediation Plan (v2)**: Phased plan to eliminate eval cheats, establish an encrypted ground-truth vault, enforce anti-cheat invariants (INV-AC1..AC6), implement honest benchmarks on T0–T4 corpora, and uplift grouping and extraction. |
| [**`../docs/ROADMAP.md`**](../docs/ROADMAP.md) | **Canonical Milestone Roadmap**: Single canonical roadmap tracking completed milestones (M1–M16, eval remediation), Gate B certification, and prioritized backlog. |
| [**`../README.md`**](../README.md) | **Repository Root Overview**: High-level project summary, prerequisites, CLI usage, environment variables, test commands, and quick-start instructions. |

---

## Repository Directory Map

```
.
├── pyproject.toml              # Python PEP 517/621 package metadata, dependencies & pytest config
├── recipeboxer.spec            # PyInstaller standalone binary packaging specification
├── setup.sh / setup.ps1 / .bat # Cross-platform environment bootstrap scripts
├── run.sh / run.ps1 / .bat     # Cross-platform application launch scripts
├── build.sh / build.ps1        # Cross-platform production build and packaging scripts
├── test.sh / test.ps1          # Cross-platform automated test runners (2,570+ Python tests)
├── README.md                   # User-facing project overview and quick start
├── ROADMAP.md                  # Pointer redirecting to docs/ROADMAP.md
├── SCRIPTS.md                  # Comprehensive script usage and troubleshooting guide
├── _agents/                    # Authoritative AI agent & contributor guidance directory
│   ├── README.md               # This index and onboarding guide
│   ├── ARCHITECTURE.md         # Full backend & frontend architectural breakdown
│   ├── INVARIANTS.md           # Critical system invariants and guardrails (incl. Anti-Cheat INV-AC1..AC6)
│   ├── TESTING_GUIDELINES.md   # Testing standards, non-cheating tests, pytest & Vitest guides
│   ├── EXTENDING_RECIPEBOXER.md# Playbooks for source providers, prompts, and exporters
│   └── remediation/            # Evaluation remediation plan and work packages
│       └── REMEDIATION_PLAN.md # Canonical evaluation remediation & cheat removal plan
├── recipeboxer/                # Core Python backend package
│   ├── __init__.py             # Package version (__version__ = "0.1.0")
│   ├── cli.py                  # CLI parser, uvicorn startup, freeze_support
│   ├── config.py               # Pydantic Settings V2 configuration management
│   ├── models/                 # Domain schemas (ScannedCard, Fingerprint, RecipeSchema, etc.)
│   ├── storage/                # SQLite WAL caches (FingerprintCache, SessionStore)
│   ├── vision/                 # Visual fingerprinting, heuristics, and CIELAB color math
│   ├── ingestion/              # Card scanning, validation, and parallel/batch runners
│   ├── correlation/            # Directed sequence transition verifier & path chaining optimizer
│   ├── extraction/             # Multimodal recipe transcription into RecipeSchema
│   ├── ai/                     # LLMClient, GenAIClient, GeminiBatchRunner (batch.py), CostLedger/PriceTable
│   ├── exporter/               # 9 recipe exporters + image_utils.py (region cropping, PDF XObject dedup)
│   └── api/                    # FastAPI REST routes, SSE events, and SPA static hosting
│       └── static/             # Gitignored Vite build output (built on demand by setup.*/build.*)
├── frontend/                   # React 18+ TypeScript SPA source
│   ├── package.json            # NPM dependencies (React 18, TypeScript, Tailwind, Lucide, Vitest)
│   ├── vite.config.ts          # Vite build config with outDir: recipeboxer/api/static
│   ├── src/
│   │   ├── App.tsx             # Root container, SSE listener, view router
│   │   ├── components/         # Ingestion, HITL Workspace, Viewer, Recipe Editor, Export
│   │   ├── hooks/              # Custom hooks (useSSE, useKeyboard, useImageViewer, etc.)
│   │   ├── utils/              # API fetch client and client-side formatters/exporters
│   │   └── types/              # TypeScript interfaces mirroring backend domain models
│   └── tests/                  # Vitest frontend unit and component test suites (408 tests across 35 files)
└── tests/                      # Python pytest test suites (2,570+ tests)
    ├── conftest.py             # Test harness, fixtures, mock Gemini client, synthetic decks
    ├── test_e2e_4tier_suite.py # 165 comprehensive tests covering all 15 project features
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
# Run all Python backend tests
./test.sh

# Run all Frontend Vitest tests (408 tests across 35 files)
cd frontend && npm test -- --run

# Run both in sequence
./test.sh && cd frontend && npm test -- --run
```

### 3. Launching the Local Application Server
```bash
# Start FastAPI backend and serve static SPA on http://127.0.0.1:8000
./run.sh

# Start backend in development mode with auto-reload
recipeboxer --reload --host 127.0.0.1 --port 8000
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
   - Offline tests must use dedicated fixtures from `tests/conftest.py` (such as `MockGeminiClient` or `synthetic_card_deck`), never hardcoded bypasses in `recipeboxer/`.

2. **Regression Gate — 100% Pass Rate**:
   - Keep all Python pytest (`./test.sh`) and Frontend Vitest (`cd frontend && npm test -- --run`) suites passing at 100%.
   - Zero test failures or regressions are permitted. After every code modification, run the relevant backend/frontend suites (plus `tests/anticheat/test_static_invariants.py`) and ensure `npm run build` succeeds.

3. **Respect System Invariants**:
   - Read and adhere to [**`_agents/INVARIANTS.md`**](INVARIANTS.md) before modifying storage, API routing, CSV serialization, HITL barrier synchronization, or frontend event handling.

4. **Minimal Change Principle**:
   - Modify only the files strictly required for your assignment.
   - Do not perform unrelated refactoring or rewrite untouched logic.
   - Always inspect files (`view_file`) prior to making edits.

5. **Roadmap Discipline**:
   - When completing features or milestones, update [**`docs/ROADMAP.md`**](../docs/ROADMAP.md) following the status tagging conventions (`[x] Completed`, `[~] In Progress`, `[ ] Planned`).
