# RecipeBoxer

Turn a shoebox, binder, or stack of family recipe cards into clean, structured digital recipes and lasting heirloom cookbooks.

RecipeBoxer is built for real-world kitchen archives: faded cursive index cards, typed notes, newspaper clippings, front-and-back cards, multi-recipe cookbook pages, and the stray grocery lists mixed in with them. It uses Gemini multimodal models to read and group your scans, pauses for quick side-by-side human review where judgment matters, and exports to the formats you actually want to keep.

---

## From Shoebox to Heirloom Cookbook

1. **Bring your box as-is.** Scan or photograph cards into a local folder (see [CAPTURING.md](CAPTURING.md) for phone, scanner, and photo-transfer tips), drag-and-drop them in the web UI, or pull from Google Photos, Google Drive, or cloud storage (S3 / GCS). Re-running on a growing collection automatically skips cards already seen (via SHA-256 content hashing) so you never pay to process the same card twice.
2. **Review groupings and multi-recipe pages side-by-side.** RecipeBoxer pairs fronts with backs and chains multi-card recipes (`Part 1 of N`), then pauses in a keyboard-driven review queue (`Space` to approve, `S` to skip, `B` to keep standalone, `X` to reject, `Tab` for alternate matches). You can reorder cards, split a cookbook page containing multiple recipes into separate cropped regions, and skip non-recipe clutter like blank backs or handwritten shopping lists.
3. **Edit transcripts next to the original scan.** The 50/50 split-screen editor puts the card image beside the structured ingredients and directions, with synchronized pan/zoom (up to 400%), 90° rotation, brightness/contrast controls, and negative inversion for faint pencil. Ambiguous or damaged handwriting is marked with `UNCERTAIN` underlines or `[illegible: faded/stain/torn]` badges instead of being silently guessed.
4. **Create lasting family artifacts.** Organize recipes by Course, Contributor, Tags, Alphabetical, or custom drag-and-drop order, then export into the formats below—from print-ready cookbooks to recipe apps and long-term backups.

---

## Output Formats & Family Artifacts

### Cookbooks to Print & Share
All three document formats share RecipeBoxer's curation toolbar: pick from 5 grouping presets (**Course**, **Contributor**, **Tags**, **Alphabetical**, or **Custom** drag-and-drop order) to generate chapter divider pages and a styled Table of Contents.

- **Printable PDF:** Print-ready heirloom cookbook with a title page, right-aligned dot-leader Table of Contents, page numbering, and embedded card scans. Multi-recipe pages are cropped down to each recipe's region by default, and shared full-page images are deduplicated once inside the PDF to keep file sizes small.
- **Heirloom Word (`.docx`):** Fully editable Microsoft Word / LibreOffice cookbook with chapter dividers, metadata tables, and embedded card photos—ideal when relatives want to add family stories, photos, or custom cover notes before printing.
- **Google Docs:** Exports directly to a formatted Google Doc (or a downloadable HTML archive fallback) with embedded card images for easy online family collaboration.

### Everyday Cooking & Recipe Apps
- **Paprika (`.paprikarecipes`):** Compressed gzip archive ready for one-click import into Paprika, with each recipe's hero card photo (cropped automatically when split from a multi-recipe page) embedded cleanly.
- **Plan To Eat CSV:** Bulk-import spreadsheet built to Plan To Eat's strict 9-column RFC 4180 CSV spec with CRLF line endings.
- **Cooklang (`.cook`):** Plain-text culinary markup annotating `@ingredient{}`, `#cookware{}`, and `~timer{}` inline for Cooklang-compatible apps and CLI tools.

### Notes, Web & Long-Term Backups
- **Obsidian Markdown (`.md`):** Clean recipe notes with YAML frontmatter (`source_regions` metadata included) and shared `![[image.jpg]]` wikilink embeds so your vault keeps a single copy of each scanned page.
- **Schema.org JSON-LD:** Standard `Recipe` structured data (`@graph`, `HowToStep`, ISO 8601 durations) ready for recipe blogs or static web sites.
- **Raw JSON:** Complete, lossless `RecipeSchema` JSON export for custom scripts or archival data dumps.
- **Portable `.recipeboxer` Project Archives:** Self-contained compressed project files storing your original card scans (content-addressed by SHA-256), groupings, review decisions, marginalia, and edited recipes. Save a project to share with family, pick up editing on another computer, or pass as a baseline when scanning more cards later.

---

## Getting Started

### Prerequisites

- **Python 3.10+** (3.10 through 3.14 supported)
- **Node.js 18+ and npm** (for building and testing the React UI)
- **Google Gemini API key** *(optional for UI exploration and offline tests; required to analyze and transcribe cards)* — set `GEMINI_API_KEY` in a `.env` file or shell environment, or paste it into the **Settings** tab in the web UI.

> [!TIP]
> **Family photo privacy & spend control:** On Gemini's free tier, Google may use submitted images and prompts to improve its products, and daily request quotas are very tight. For personal or sentimental family recipes, we recommend a **Paid (Pay-As-You-Go) API key** with a hard monthly budget in Google AI Studio plus a per-run spend cap in RecipeBoxer Settings. See [docs/USER_GUIDE.md](docs/USER_GUIDE.md) for cost estimates and setup details.

### Install & Run

**macOS & Linux:**

```bash
# 1. Create .venv, install Python dependencies, and build the React UI
./setup.sh

# 2. Start the server and open http://127.0.0.1:8000
./run.sh
```

**Windows (PowerShell):**

```powershell
# If PowerShell blocks local scripts in this session:
# Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

.\setup.ps1
.\run.ps1
```

**Windows (Command Prompt):**

```cmd
setup.bat
run.bat
```

Once running, open **`http://127.0.0.1:8000`** in your browser. An interactive 6-step guided tour greets first-time visitors (and can be reopened anytime from the **Tour** button in the header).

> [!NOTE]
> The React UI builds automatically into `recipeboxer/api/static/` during `./setup.sh` (and `.\setup.ps1` / `setup.bat`) whenever `npm` is available and the bundle isn't built yet. You do not need to run a separate frontend dev server for normal use.

### Cutting API Costs by 50% on Large Boxes (`--batch`)

If you are digitizing a large box and don't need instant card-by-card streaming, opt into **Background Batch Mode**:

- **In the Web UI:** Toggle **Save 50% (Background Batch Mode)** in the Ingestion configuration panel before starting a session.
- **On the CLI:** Pass `--batch` to the headless analyzer:
  ```bash
  recipeboxer analyze --input ./my-cards --out ./results.json --batch
  ```

Background Batch Mode routes Stage 2 (`FINGERPRINT`), Stage 3 (`SET_VERIFY`), and Stage 5 (`TRANSCRIBE`, `STRUCTURE`, flagged `CONSISTENCY`) calls through the Gemini Batch API for a **50% API cost discount** in exchange for asynchronous turnaround.

### Common CLI & Configuration Options

```bash
# Bind to a different host/port (e.g., to access from another device on your LAN)
./run.sh --host 0.0.0.0 --port 8080

# Headless batch run with an explicit spend cap and quality profile
recipeboxer analyze --input ./my-cards --out ./results.json --profile balanced --budget-usd 5.00
```

Configuration can be set via environment variables or a `.env` file in the repository root:

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | *(unset)* | Gemini API key for live card analysis (`RECIPEBOXER_GEMINI_API_KEY` also accepted) |
| `RECIPEBOXER_API_HOST` | `127.0.0.1` | FastAPI server bind address |
| `RECIPEBOXER_API_PORT` | `8000` | FastAPI server port |
| `RECIPEBOXER_MAX_CONCURRENCY` | `5` | Maximum concurrent ingestion tasks |
| `RECIPEBOXER_CACHE_DIR` | `.cache/recipeboxer` | SQLite fingerprint cache, session store, and thumbnails |
| `RECIPEBOXER_EXPORT_DIR` | `exports` | Default output directory for exports |

---

## How It Works & Technical Overview

Under the hood, RecipeBoxer is a FastAPI + SQLite (WAL) backend paired with a React/TypeScript SPA, running a four-stage digitization pipeline:

1. **Ingestion & Visual Fingerprinting**: Hashes incoming image bytes (SHA-256) to skip previously processed cards, extracts pixel-level substrate cues (CIELAB paper color, ruling lines, ink characteristics, mirrored stain bleed-through), and runs upfront visual fingerprinting and OCR.
2. **Grouping & Correlation**: Real recipe boxes often use identical index stock across dozens of cards, so raw visual similarity isn't enough. RecipeBoxer weights physical features relative to the whole deck (`DeckBackground` likelihood ratios), scores text and ingredient continuity across card boundaries, verifies candidate sets with bounded LLM calls (`SetVerifier`), and solves a global path cover to propose single cards, multi-part sequences, multi-recipe page splits, and non-recipe distractors.
3. **HITL Review & Structured Extraction**: The pipeline pauses cooperatively (`asyncio.Event`, no thread locks held) for review in the web UI (or `--auto-approve` in headless runs, which automatically skips `LIKELY_REJECT` non-recipes and auto-splits multi-recipe pages via `proposed_regions`). Approved sequences proceed through verbatim transcription (or clean upfront transcript reuse), Schema v2 structuring, Pydantic validation/repair, and fuzzy grounding checks against the transcript—flagging uncertain words or illegible regions rather than inventing text.
4. **Export & Packaging**: Serializes verified recipes and cropped/linked scan images across 9 culinary and archival formats or into a `.recipeboxer` archive.

### Model Defaults & Quality Profiles

RecipeBoxer defaults to **Gemini 4 Hydrogen** (`gemini-4-hydrogen`) for fast visual fingerprinting, grouping, and balanced extraction, and **Gemini 4 Neon** (`gemini-4-neon`) for deep reasoning, judging, and the `best` profile:

- **`economy`**: Uses `gemini-3.5-flash-lite` for fingerprinting/verification and `gemini-4-hydrogen` for transcription/structuring. Best for clean printed cards and clippings.
- **`balanced`** *(default)*: Uses `gemini-4-hydrogen` across pipeline stages with adaptive thinking and grounding checks. Best for everyday mixed handwritten and typed boxes.
- **`best`**: Upgrades verification, transcription, structuring, and repair to `gemini-4-neon` with an extended thinking budget and secondary self-consistency reads. Best for faded pencil, damaged cards, and difficult cursive.

All three profiles respect per-run and monthly USD spend caps (`BudgetGuard`) and work with the opt-in `--batch` / Background Batch Mode for 50% lower token pricing.

### Honest Evaluation Philosophy

An October 2026 internal audit found earlier benchmarks were compromised by manifest lookups, filename heuristics (`front`/`back`), and canned fallback recipes. We stripped those out and now enforce six strict anti-cheat invariants (`INV-AC1`–`INV-AC6`) with static AST checks and runtime canaries. All official benchmarks run the production CLI as a black-box subprocess inside a sandboxed `sys.addaudithook` environment, scored offline against `age`-encrypted ground truth. See [docs/EVALS.md](docs/EVALS.md) for the full methodology and current baselines.

---

## Documentation Index

### User & Architecture Docs

- [CAPTURING.md](CAPTURING.md) — Practical guide to photographing or scanning recipe cards (Google Pixel, Samsung Galaxy, other Android phones, iPhone, and flatbed/sheetfed scanners) and transferring them without losing timestamps.
- [docs/USER_GUIDE.md](docs/USER_GUIDE.md) — API key setup, privacy guidance, quality profiles, spend caps, legibility markers, and exporting.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Pipeline stages, `DeckBackground` likelihood ratios, path-cover optimization, `LLMClient` & `BudgetGuard`, and Schema v2.
- [docs/EVALS.md](docs/EVALS.md) — Corpus tiers (`T0`–`T4`), black-box harness, `age`-encrypted vault, metrics, and honest baselines.
- [docs/TEST_INFRA.md](docs/TEST_INFRA.md) — Anti-cheat static/canary suites, hermetic key isolation, and test triage.
- [docs/CI.md](docs/CI.md) — Two-workflow CI evaluation split and maintainer secret setup.
- [docs/ROADMAP.md](docs/ROADMAP.md) — Completed milestones and active engineering backlog.

### Contributor & Developer References

- [CONTRIBUTING.md](CONTRIBUTING.md) — Dev environment, offline/live/score test tiers, anti-cheat rules, and PR workflow.
- [SCRIPTS.md](SCRIPTS.md) — Cross-platform setup, run, test, and PyInstaller packaging scripts (`build.sh` / `build.ps1`).
- [_agents/README.md](_agents/README.md) — Fast-orientation index for engineers and coding agents.
- [_agents/ARCHITECTURE.md](_agents/ARCHITECTURE.md) — Module-by-module backend and React SPA architecture.
- [_agents/INVARIANTS.md](_agents/INVARIANTS.md) — Non-negotiable architectural and anti-cheat invariants (`INV-AC1`–`INV-AC6`, SQLite WAL, CSV RFC 4180, Archive ZipSlip).
- [_agents/TESTING_GUIDELINES.md](_agents/TESTING_GUIDELINES.md) — Pytest/Vitest conventions, `ScriptedLLMClient` doubles, and regression checklists.
- [_agents/EXTENDING_RECIPEBOXER.md](_agents/EXTENDING_RECIPEBOXER.md) — How to add new ingestion sources, prompt branches, and export formats.

---

## License

Licensed under the terms in [LICENSE](LICENSE).
