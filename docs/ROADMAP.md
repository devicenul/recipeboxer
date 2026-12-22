# RecipeBoxer Strategic Roadmap & Milestone Tracking

This document serves as the single canonical roadmap and prioritized backlog for **RecipeBoxer**. It tracks completed product milestones (M1–M16), the eval-cheat remediation lifecycle (Gate A & Gate B), remaining prioritized engineering work, deferred maintainer operations, and items waiting on user input.

---

## Roadmap Status Conventions

All roadmap items and milestones use standardized status tags:

- `[x] Completed`: Fully implemented, verified against testing suites, and integrated with zero regressions.
- `[~] In Progress`: Active milestone or feature currently under active implementation or review.
- `[ ] Planned`: Approved future enhancement in the prioritized backlog.

---

## 1. Completed Milestones

### 1.1 Product Milestones (M1–M16)

The following table summarizes the foundational product milestones. Where an original claim was superseded or identified as an evaluation cheat during the October 2026 audit, a **Superseded:** note is preserved for historical accuracy.

| Milestone | Title | Key Deliverables & Historical Record | Status |
|:---:|---|---|:---:|
| **M1** | **Backend Architecture & Core Domain Engine** | Python package structure, Pydantic V2 models (`VisualFingerprint`, `RecipeSchema`), CIELAB $\Delta E$ color math, scan proximity decay, horizontally mirrored stain bleed-through, ruling/ink heuristics, greedy bipartite matching optimizer.<br>*Superseded:* Model defaults upgraded from Gemini 3.7/2.5 to `gemini-3.8-flash` / `gemini-3.1-pro`. Greedy bipartite matching superseded by global `path_cover` DAG correlation with `DeckBackground` likelihood ratios. Filename-based ink/ruling heuristics removed (INV-AC2). | `[x] Completed` |
| **M2** | **FastAPI REST & SQLite WAL Persistence** | FastAPI ASGI application, thread-safe `FingerprintCache` (SHA-256 cache), relational `SessionStore` (sessions, cards, proposals, recipes), secure card image streaming, multipart uploads, CLI runner. | `[x] Completed` |
| **M3** | **Real-Time SSE & HITL Review Pipeline** | Server-Sent Events stream (`/api/events`), cooperative async barrier (`approval_event` & `cancellation_event`), Rapid Review Queue, Candidate Drawer ranking, 3+ card multi-part recipe grouping trays, global hotkey shortcuts. | `[x] Completed` |
| **M4** | **Multi-Format Exporters & Schema.org JSON-LD** | Plan To Eat RFC 4180 9-column CSV serializer with CRLF terminators, Schema.org Recipe JSON-LD exporter (`HowToStep`, `@graph`, ISO 8601 duration parser), standard JSON serializer, and download endpoints.<br>*Superseded:* All serializers updated to Schema v2 during Phase 4 remediation. | `[x] Completed` |
| **M5** | **React 18+ TypeScript SPA & Static Embedding** | React 18 SPA with Vite, Tailwind CSS, Lucide icons, custom hooks (`useSSE`, `useKeyboard`, `useImageViewer`, `useRecipeForm`, `useTheme`), interactive pan/zoom/filter card viewer, Vite build contract directly into `recipeboxer/api/static`, SPA catch-all fallback with `/api` 404 guard. | `[x] Completed` |
| **M6** | **Agent Guidance, Invariants & Repository Structure** | Complete `_agents/` documentation directory (`README.md`, `ARCHITECTURE.md`, `INVARIANTS.md`, `TESTING_GUIDELINES.md`, `EXTENDING_RECIPEBOXER.md`), 4-tier testing guide, extension playbooks, and standardized roadmap persistence conventions.<br>*Superseded:* Invariants expanded with non-negotiable Anti-Cheat invariants (INV-AC1..INV-AC6). | `[x] Completed` |
| **M7** | **License Compliance & Dependency Vetting Audit** | Full automated audit of 60+ Python and 17+ npm dependencies confirming 100% GPLv3 compatibility; formalized Invariant 8 in `_agents/INVARIANTS.md`. | `[x] Completed` |
| **M8** | **Sample Card Corpus, Provenance & Synthetic Generator** | 48 high-resolution historical card fixtures across 6 modalities (24 recipes), CC0/public domain provenance guide (`tests/fixtures/sample_cards/README.md`), strict Pydantic `manifest.json`, procedural generator tool (`recipeboxer/tools/card_generator.py`), and pytest loader fixtures.<br>*Superseded:* Initial corpus was 100% synthetic (contrary to early provenance claims) and contained answer keys. Demoted to Tier T0 (train/fixture only). `manifest.json` SHA lookups excised (INV-AC1/AC3). Generator extracted to standalone `cardforge/` package (Decision D8). | `[x] Completed` |
| **M9** | **Agent & Prompt Evaluation Harness & Benchmark Suite** | Quantitative metric suite (Pairing F1, Levenshtein CER/WER, Plan To Eat / Schema.org schema conformity), LLM-as-a-Judge semantic rubric evaluator (`recipeboxer/evals/judge.py`), golden dataset benchmark runner CLI (`evals/run_benchmarks.py`), and 65 unit/integration tests.<br>*Superseded:* Legacy eval harness allowed manifest hash lookups, filename heuristics, and offline mock judge (returning 4.96/5.0). Completely replaced by black-box isolated subprocess runner (`evals.harness.run`), audit hooks (`sut_boot.py`), age-encrypted vault, and Hungarian scorer (`evals.score`). Test counts predate honest harness. | `[x] Completed` |
| **M10** | **Adaptive Vision Prompts, Antigravity Skills & CV Tools** | Deterministic CV preprocessing (coarse-to-fine projection deskewing $\pm 1^\circ$, border cropping, CLAHE contrast enhancement, CIE $L^*a^*b^*$ clustering), Antigravity domain skills (`vintage-handwriting-ocr`, `print-clipping-extractor`), modality classifier (95.7% accuracy), and dynamic thinking budget allocation.<br>*Superseded:* Router manifest SHA lookups excised; router and prompt branches re-grounded on genuine visual features. | `[x] Completed` |
| **M11** | **Archival Document Generation & Extended Exporters** | Google Docs batch update archival exporter with card scan embedding, offline OpenXML DOCX & printable PDF cookbook generators, Obsidian Markdown with YAML frontmatter, Cooklang (`.cook`), Paprika (`.paprikarecipes`), FastAPI export endpoints, and React frontend export UI integration. | `[x] Completed` |
| **M12** | **Cloud & External Source Providers** | Unified `BaseSourceProvider` abstraction, Google Photos Library API connector with OAuth2 auto-refresh & album filtering, Google Drive folder selector, S3/GCS bucket connectors, REST source management endpoints, and React album picker UI. | `[x] Completed` |
| **M13** | **Interactive UI Guided Tour, User Guide & MVP Packaging** | Accessible 6-step interactive onboarding tutorial overlay (`frontend/src/components/tutorial/`), complete multi-platform documentation and architecture walkthrough (`README.md`), CLI option verification (`--concurrency`), and standalone PyInstaller packaging verification. | `[x] Completed` |
| **M14** | **Open-Ended N-Part Sequence Correlation & Model Modernization** | Clean-break deprecation of `front_card_id`/`back_card_id` across models and schemas; directed transition graph and DAG maximal path chaining ($N \ge 1$); dynamic SQLite `session_proposals` sequence migration; unified "Part 1 of N" HITL UI with drag-and-drop reordering, split, and merge; sequence-preserving multimodal extraction and 9 exporters; 1,660 passing tests.<br>*Superseded:* Directed transition graph upgraded during remediation to `DeckBackground` collection likelihood ratios, candidate ranking, and global `path_cover`. Test counts predate honest test triage. | `[x] Completed` |
| **M15** | **Integration Findings Resolution & Eval Anti-Cheating Hardening** | Dynamic OS-adaptive folder import path placeholders (`C:\...`, `/Users/...`, `/home/...`), evaluation filename and metadata obfuscation/sanitization (`obfuscation.py`, `runner.py`) preventing LLM cheating, authentic public domain magazine/box/can label clippings added to corpus, and interactive Google Identity Services (GIS) OAuth popup authorization for Docs export and Drive/Photos ingestion; 1,592 pytest + 290 vitest tests passing.<br>*Superseded:* Obfuscation layer in M15 was audited in 2026-10 and found vulnerable (original SHA survived obfuscation, in-memory de-obfuscation registry, offline mock judge, canned fallbacks). Replaced by cryptographic vault and black-box subprocess sandbox. | `[x] Completed` |
| **M16** | **Multi-Session Project Persistence & Export Curation** | Portable `.recipeboxer` ZIP archive format with content-addressed SHA-256 asset storage, project save/import/merge REST endpoints, incremental duplicate-skipping ingestion engine, 5 export curation grouping presets (Course, Contributor, Tag, Alphabetical, Custom) with manual drag-and-drop reordering, styled section divider pages and TOCs across DOCX, PDF, and Google Docs; 1,848 pytest + 357 vitest tests passing.<br>*Superseded:* Test counts predate the 2026-10 honest evaluation triage. | `[x] Completed` |

---

### 1.2 Eval-Cheat Remediation (2026-10)

Following an internal audit that uncovered answer-key lookups, filename heuristics, and canned fallbacks, the codebase underwent a comprehensive 7-phase remediation ([`_agents/remediation/REMEDIATION_PLAN.md`](../_agents/remediation/REMEDIATION_PLAN.md)):

```mermaid
flowchart TD
    P0["Phase 0: Guardrails, Baseline & Invariants\n(pre_remediation.json, INV-AC1..6)"] --> P1["Phase 1: Vault, Corpora & Harness\n(age encryption, CardForge, T1-T3, run.py)"]
    P0 --> P2["Phase 2: Cheat Removal & Triage\n(excised manifest SHA, canned recipes, filename regex)"]
    P1 --> GA["Gate A: Certified Honest Baseline\n(honest_v0.json recorded, canaries pass)"]
    P2 --> GA
    GA --> P3["Phase 3: Grouping Uplift\n(DeckBackground LR, content continuity, path cover)"]
    GA --> P4["Phase 4: Extraction Hardening\n(Schema v2, verbatim transcription, grounding, repair)"]
    P3 --> P5["Phase 5: Red-Team Challenger Audits\n(REDTEAM-2/3, WP-RT3FIX, SUT sandbox, ece_all)"]
    P4 --> P5
    P5 --> GB{"Gate B: Post-Uplift Benchmark\n(honest_v1.json, T1/T2/T3, tag gate-b)"}
```

- `[x]` **Phase 0 (Guardrails, Baseline & Invariants)**: Formalized non-negotiable anti-cheat invariants INV-AC1..INV-AC6 in [`_agents/INVARIANTS.md`](../_agents/INVARIANTS.md), recorded contaminated baseline [`evals/baselines/pre_remediation.json`](../evals/baselines/pre_remediation.json), created test triage catalog `evals/triage.yaml`, and calibrated live token pricing.
- `[x]` **Phase 1 (Vault, Corpora & Harness)**: Implemented multi-recipient `age` ground-truth vault (`evals/vault.py`), isolated synthetic card generator into standalone [`cardforge/`](../cardforge/), curated public-domain real-web archive Tier T3, built black-box runner with runtime audit hooks (`evals/harness/run.py`, `sut_boot.py`), and authored secure CI architecture ([`docs/CI.md`](CI.md)).
- `[x]` **Phase 2 (Cheat Removal & Test Triage)**: Excised all manifest SHA tables, canned recipe fallbacks, and filename heuristics from `recipeboxer/`. Added typed `StageFailure` models. Triaged over 45 contaminated tests.
- `[x]` **Gate A (Certified Honest Baseline)**: Anti-cheat canaries green. Certified honest baseline recorded in [`evals/baselines/honest_v0.json`](../evals/baselines/honest_v0.json) on pre-uplift code across T1 (d01–d03) and T3 on 2026-10-15.
- `[x]` **Phase 3 (Grouping Uplift)**: Implemented collection-relative likelihood ratio weighting (`DeckBackground`), content continuity analysis (`recipeboxer/correlation/content.py`), set-level LLM verification with quote extraction (`SetVerifier`), isotonic calibration (`LinkCalibrator`), and global path cover optimization (`path_cover`).
- `[x]` **Phase 4 (Extraction Hardening & Schema v2)**: Built 7-stage extraction pipeline (`prepare` $\rightarrow$ `transcribe` $\rightarrow$ `structure` $\rightarrow$ `repair` $\rightarrow$ `ground` $\rightarrow$ `normalize` $\rightarrow$ `consistency`), updated 9 exporters to Schema v2, and added frontend legibility indicators and spend cap controls.
- `[x]` **Phase 5 (Red-Team Challenger Audits & Hardening)**: Completed audits #2 and #3 ([`_agents/remediation/REDTEAM-2.md`](../_agents/remediation/REDTEAM-2.md), [`_agents/remediation/REDTEAM-3.md`](../_agents/remediation/REDTEAM-3.md), [`_agents/remediation/WP-RT3FIX.md`](../_agents/remediation/WP-RT3FIX.md)). Enforced SUT sandbox isolation (`prepare_sut_sandbox` with private `HOME`, temp dirs, and strict allowlists), honest ECE evaluation (`ece_all` counting unmatched predictions), eliminated hardcoded fallback confidences, and killed 100% of mutation canaries.
- `[x]` **Phase 6 / Gate B Certification (`gate-b`, `honest_v1.json`)**: Passed 2026-10-15 and tagged `gate-b`. Certified post-uplift baseline across held-out Tier T2 (B-Cubed F1 `0.9210`, Kendall $\tau = 1.0000$), large homogeneous deck `d04` (319 cards in $O(N \cdot k)$ with 1,086 calls and zero false merges), and real-web Tier T3 (antique set, archived as T3A on 2026-10-16). See [`docs/EVALS.md`](EVALS.md) for full metrics.

---

### 1.3 Phase 1: Grouping UX, Signals, Gemini 4, Batch API & Multi-Recipe Support (2026-12)

Shipped across 4 waves + pre-eval wiring (`3c50ea8` on `main`):
- **Wave 1 (HITL UX, Capture Signals & Non-Recipe Triage)**:
  - Side-by-side zoomable `CandidateCompareModal` in HITL drawer, default filtering of already-grouped/approved/rejected cards with 1-click toggles, and auto-detach on candidate reassignment.
  - Fixed inverted `capture_gap` prior in `background.py` (EXIF-only), guaranteed EXIF-ordered forward neighbor retention in `ranking.py`, and added opt-in `ScanOrderMode` (`unordered`, `sequential`, `split_stack`, `split_stack_reversed`).
  - Added deterministic `ink_density` blank-card detection, `content_category` / `is_likely_reject()` gating (`LIKELY_REJECT` proposals & drawer footer), and enriched `/api/hitl/candidates`.
- **Wave 2 (Gemini 4 Model Upgrade & Batch Pricing)**: Upgraded defaults to `gemini-4-hydrogen` (Flash tier) and `gemini-4-neon` (Pro tier) across `config.py`, `pricing.toml` (with `batch_discount = 0.5`), and frontend settings/launchers.
- **Wave 3 (Upfront Unified OCR & Gemini Batch API)**:
  - Added `full_transcript` / `illegible_spans` / `ocr_confidence` to `fingerprint_v2`, full-text deterministic `content_xref` / `step_continuity`, two-tier text-first `SetVerifier` with multimodal escalation, and Stage 5 clean-transcript reuse.
  - Implemented `GeminiBatchRunner` (`client.aio.batches` + File API JSONL upload), `LLMClient.generate_batch()`, 0.5× batch pricing + pre-submission `BudgetGuard`, SQLite `batch_jobs` tracking, `--batch` CLI/eval flag, and Stage 2/3 batch wiring.
- **Wave 4 & Repo Hygiene (Multi-Recipe Pages, Statics, Docs)**:
  - Added `CardRegion` (`bbox`) cropping in `image_prep.py` / `ExtractionPipeline`, HITL `MultiRecipeSplitModal`, cropped-region embedding across PDF/DOCX/Google Docs/Paprika, Obsidian `source_regions` + shared wikilinks, and PDF XObject SHA-256 deduplication.
  - Untracked compiled SPA assets (`recipeboxer/api/static/` now built on demand by `setup.*`/`build.*`), added `sut_boot.py` macOS `realpath` + system read roots, and rewrote `README.md` / `CONTRIBUTING.md` around user journeys.
  - Recorded first modern-T3 batch diagnostic run (`evals/reports/phase1_t3_batch/`, 50 cards, 200 calls, 46 recipes, `$3.16` total: Batch Stages 2–3 at 0.5×, Realtime Stage 5 at 1.0×).

### 1.4 Phase 2: Cost Optimization, Stage 5 Batching, Headless Multi-Recipe Auto-Split & Modern-T3 GT Drafting (2026-12)

Implemented on branch `phase2` (`e09bc7f`):
- **Headless `LIKELY_REJECT` Triage & Multi-Recipe Auto-Split**: Stage 4 (`auto_approve=True`) routes `LIKELY_REJECT`/`REJECT` cards to `unassigned_image_ids` instead of Stage 5 extraction, and auto-materializes multi-recipe pages (`contains_multiple_recipes`) using validated `proposed_regions` / `visible_titles` fallback with `target_recipe_label` extraction focus.
- **Stage 5 Batching, Thinking Calibration & Transcript Reuse**: `ExtractionPipeline.run_batch()` routes `TRANSCRIBE`, `STRUCTURE`, and flagged `CONSISTENCY` calls through `LLMClient.generate_batch()` (with `allow_partial_errors` + realtime fallback), `ledger.json` and `summarize_ledger()` serialize per-call `is_batch` audit counts, upfront clean-transcript reuse threshold was tuned to `0.80`, and `gemini-4-hydrogen` per-stage thinking budgets were calibrated (`LOW_BUDGET = 0`).
- **Live Batch Evaluations (`balanced` `--batch`)**:
  - **T3 (`evals/reports/phase2_t3_batch/`, 50 cards)**: `$1.14` total (`143` calls: `141` batch, `2` realtime) vs Phase 1 `$3.16` (`200` calls) — **63.8% cost reduction**. Grouping: B-Cubed F1 `0.8821` (up from `0.7435`), Exact Cluster Acc `0.8333` (up from `0.8000`), False Merge Rate `0.0000`, False Split Rate `0.5833` (down from `0.6667`), Distractor Rejection Rate `0.8889` (`8/9` rejected vs `0/9` in Phase 1).
  - **T1 `d04` (`evals/reports/phase2_t1_d04_batch/`, 319 cards)**: `$6.29` total (`829` calls, 100% batch) vs `honest_v1` `$8.34` (`1,086` calls) — **24.6% cost reduction**. Grouping: B-Cubed F1 `0.8179` (`honest_v1`: `0.8264`), False Merge Rate `0.0000`, False Split Rate `0.5938` (`honest_v1`: `0.5664`). Extraction (e2e): Ingredient F1 `0.8142` (`honest_v1`: `0.7285`), Qty/Unit Exact `0.8157` (`honest_v1`: `0.7780`), Hallucination Rate `0.0289` (`honest_v1`: `0.0559`), Omission Rate `0.2495` (`honest_v1`: `0.2933`).
  - **Modern-T3 Text GT Drafting**: Drafted all 48 scored recipes from images (`draft_structured --from-images`, `gemini-4-neon`) and ran `memorization_probe` (`48/49` probed, `11` flagged `>= 0.65`, `12` total excluded including `r043`, leaving `37` scored gold recipes) into `evals/vault/t3.gt.enc`. Generated the ≥20% spot-check HTML package outside the repo (`~/.cache/rb_t3_spotcheck`); provisional extraction baseline scored pending mandatory user spot-check.

### 1.5 Phase 3: Same-Stock False-Split Reduction, Modern-T3 Certification, Eval Studio & Multi-Recipe Spread Recovery (2026-12)

Implemented on branch `phase3` (merged to `main`):
- **SetVerifier Quote Normalization, Full-Transcript & Chain Context** (`semantic.py`, `set_verify_v1/v2.md`): Stripped neutral `"Anchor:"` / `"Candidate N:"` label prefixes and validated ellipsis-joined verbatim quotes (`0` false `UNVERIFIED_QUOTE` penalties vs `19` in Phase 2 `d04`), always included Stage 2 `full_transcript` on multimodal `SetVerifier` calls, and added chain-aware `chain_context` so multi-card tail calls see prior face titles and ingredients.
- **Deck-IDF Weighting & Lexical/Continuation Recall** (`background.py`, `evidence.py`, `ranking.py`): Computed collection-relative `deck_idf` in `DeckBackground.fit()` to prioritize rare shared ingredients over deck-wide staples in `content_xref`, and ensured top lexical/title-overlap/step/marker continuations reach the screening pool and adaptive-`k` candidate sets without affecting capture-order invariance.
- **Extension Anchors, Directed Negatives & Chain-Aware Pass 2 Rescue** (`guards.py`, `engine.py`): Treated explicit continuation titles (`Card 2: ... (cont.)`) as continuation faces (`has_continuation_title`), preserved forward edges from extension anchors, eliminated reverse-edge poisoning on non-primary anchors, and upgraded `_rescue_jobs()` to match unclaimed continuation fragments against tentative Pass-1 chains with `chain_context`.
- **Live `T1 d04` Batch Verification (`evals/reports/phase3_t1_d04_batch/`, 319 cards, balanced `--batch`)**:
  - **False Split Rate**: `0.4609` (down from `0.5938` in Phase 2 and `0.5664` in `honest_v1`) with **`0.0000` False Merges**.
  - **Grouping**: B-Cubed F1 **`0.8620`** (`phase2`: `0.8179`, `honest_v1`: `0.8264`), ARI **`0.6977`** (`phase2`: `0.5733`), Exact Cluster Acc **`0.6207`** (`phase2`: `0.5310`, `honest_v1`: `0.5448`), Standalone Acc `0.3896` (`phase2`: `0.3448`).
  - **Extraction (e2e) & Ops**: Ingredient F1 `0.8240`, Qty/Unit Exact `0.8240`, Direction F1 `0.8162`, Hallucination Rate `0.0320`, Omission Rate `0.2292`, ECE (`ece_all`) `0.0498` (`208/208` coverage), `857` 100%-batched calls, `$6.9077` total spend (`-17.2%` vs `honest_v1` `$8.34`), `0` retries, `0` failures.
- **Eval Curation Studio, Modern-T3 Spot-Check Certification & Scorer Fixes**: Built local web tool `evals.curation_studio` (Spot-Check Reviewer with inline Structured GT editor, Final Output Review vs. GT with `qty_unit_exact` badge & color-coded `Pred + GT` / `Pred ONLY` / `GT ONLY (missed)` face pills, Eval Set Builder, and CLI/URL deep-linking). Applied 10/49 (`20.4%`) user spot-check verdicts to `evals/vault/t3.gt.enc`. Fixed `match_recipes_by_content` (`require_face_overlap=True`) and `excluded_gold` isolation in `evaluator.py`, and surfaced `normalized_quantity`/`normalized_unit` in `Recipe.to_scoring_dict()`.
- **Archival Normalizer, Calibration Guard & Multi-Card Spread Auto-Split**: Added `#` -> `lb`, hyphenated/period-separated `<qty>-<unit>` / `<qty>. <unit>`, archaic `tea` -> `tsp`, `T. B. P.` -> `tbsp`, ditto `"` chain resolution, `NON_UNIT_WORDS` sanitization, leading `pinch`/`dash` preservation, `min_feature_std=0.03` guard in `fit_recipe_model_with_cv()`, and boundary-scoped multi-card notebook spread auto-split in `build_auto_approvals()`. Stripped stray `(from directions...)` suffixes in `_postprocess_recipe()`.
- **Live Modern-T3 Batch Results (`evals/reports/phase3b_t3_batch/`, `$1.7016`, `207` calls)**: Recovered all 10 previously omitted notebook spread recipes (**`37/37` matched, `0` omitted** vs. `10` omitted in `phase3_t3_batch`), `B-Cubed F1 0.8911`, `ARI 0.6635`, `False Merge 0.0000`, `False Split 0.5000`, `Title CER 0.1535`, `Quantity / Unit Match 0.8019`, `Direction F1 0.7690`, `Verbatim CER 0.3650`, and `0` `unit_issue` / `ocr_error` / `hidden_ing_issue` flags in 57-item manual review.

### 1.6 Phase 4: Bucket C Grouping & Rejection Fixes, EXIF Capture Wiring & Capture Guide (2026-12)

Implemented on branch `phase4` (merged to `main`):
- **EXIF Capture Wiring & Orientation Consistency**: Wired `ScannedCard.capture_meta` → `VisualFingerprint.capture` across `fingerprint.py`, `runner.py`, and `orchestrator.py` (including cache hits while stripping transient capture fields on cache writes), applied `ImageOps.exif_transpose()` consistently in `scanner.py`, `preprocessing.py`, `pixel_features.py`, and `physical_pairing.py`, added `normalize_exif_orientation_bytes()` in `fingerprint.py` and `semantic.py` (preserving exact raw bytes for `Orientation=1`), and fixed the grayscale `mode="L"` rotation crash in `pixel_features.py`.
- **Bucket C Physical, Guard, Multi-Page & Prompt Uplift**:
  - Added grayscale-aware `paper_lab` luminance fallback (`is_grayscale_image_bytes`), ruled-front → unruled-back neutrality, and `show_through >= 0.12` screening recall (`evidence.py`, `ranking.py`).
  - Exempted back-of-card cooking notes from `is_nonrecipe`, added the OOD 1-to-1 quote-verified `SetVerifier` floor when `link_ood` is unshipped, routed unlinked explicit-`False` bare dish/grocery stubs to `LIKELY_REJECT`, bypassed text-first `SetVerifier` for terse backs/notes and bleed-through (`>= 0.10`), and kept multi-recipe pages eligible as primary anchors (`guards.py`, `engine.py`, `semantic.py`).
  - Allowed continuation chaining into multi-recipe pages starting mid-recipe (`content.py`, `linkmodel.py`, `optimizer.py`) and upgraded `build_auto_approvals()` (`orchestrator.py`) to split 3+ page cookbook chains per boundary transition with top-strip continuation synthesis.
  - Added `[crossed out: ...]` transcription & deterministic stripping in `fingerprint_v2.md` and `structure.py`, and fixed multi-recipe excluded-gold matching in `evaluator.py` and `evals/curation_studio/server.py` alongside `r012`/`r043` T3 GT cleanup.
- **Documentation**: Authored plain-English [`CAPTURING.md`](../CAPTURING.md) (Pixel 9–11 & Fold, Samsung Galaxy S24–S26 / Z Fold / A-Series, generic Android, iPhone, flatbed/sheetfed scanners, and EXIF-safe macOS/Windows/Linux transfers) linked from [`README.md`](../README.md), and audited/synced `_agents/*`, `docs/ARCHITECTURE.md`, `docs/EVALS.md`, and `PROJECT.md`.
- **Live Modern-T3 Batch Results (`evals/reports/phase4_t3_batch/`, `$1.6718`, `193` calls — 5/5 Bucket C targets fixed)**:
  - **Grouping**: B-Cubed F1 **`0.9873`** (`Precision 1.0000`, `Recall 0.9750`), ARI **`0.9517`** (`phase3b`: `0.6635`), Exact Cluster Acc **`0.9667`** (`phase3b`: `0.8333`), Recipe Set Exact Acc **`1.0000` (`37/37`)**, Card Order Kendall $\tau = 1.0000$, False Merge Rate **`0.0000`**, False Split Rate **`0.0909`** (`phase3b`: `0.5000`), Distractor Rejection **`1.0000` (`0` leaks)**.
  - **Extraction (matched)**: `37/37` matched (`0` omitted, `12/12` excluded), Title CER **`0.1055`** (`2-card: 0.0000`), Ingredient F1 **`0.5511`** (`2-card: 0.4647`), Qty/Unit Match **`0.8186`**, Direction F1 **`0.7989`**, Hallucination **`0.3877`**, Omission **`0.3747`**, ECE (`ece_all`) `0.4240` (awaiting Phase 5 real-card calibration deck).

---

## 2. Gate B Certification & Done Criteria

**Gate B** marked the completion of the post-uplift evaluation and pipeline hardening phase. All four non-negotiable Gate B done criteria were certified:

1. **T2 Held-Out Generalization**: The remediated pipeline statistically outperforms `honest_v0` across grouping and extraction on the uninspected, held-out Tier T2 (B-Cubed F1 `0.9210` vs `0.8040` on Gate A T1; exact cluster accuracy `0.8278` vs `0.4722`; Kendall $\tau = 1.0000$).
2. **d04 Homogeneous Scaling**: The 319-card homogeneous deck `d04` (omitted from Gate A due to $O(N^2)$ verification scaling requiring $>50,000$ calls) executed cleanly in $O(N \cdot k)$ with 1,086 calls and $8.34 total spend, achieving B-Cubed F1 `0.8264` and zero false merges.
3. **Red-Team Challenger #3 Clean**: Comprehensive adversarial challenger audit confirmed zero eval cheats, strict SUT sandbox isolation (`prepare_sut_sandbox` with private `HOME` and filesystem read allowlist), honest ECE evaluation (`ece_all` counting unmatched predictions), elimination of hardcoded confidence fallbacks, and 100% of mutation canaries killed.
4. **Baseline Committed**: Certified post-uplift baseline [`evals/baselines/honest_v1.json`](../evals/baselines/honest_v1.json) and encrypted outputs archive `honest_v1_outputs.tar.gz.enc` recorded.

---

## 3. Prioritized Remaining Work

The following backlog tracks remaining engineering work across quality, extraction, test hygiene, architecture, and cloud integration.

| Priority | Track | Item | Description | Target Milestone |
|:---:|---|---|---|:---:|
| **P1** | **Phase 2 / Cost** | ~~**Skip `LIKELY_REJECT` under `auto_approve=True`**~~ | **Done (Phase 2, `e09bc7f`)**: Stage 4 routes `recommended_action` in `{"LIKELY_REJECT", "REJECT"}` to `unassigned_image_ids` under `auto_approve=True`, eliminating distractor Stage 5 spend (`8/9` distractors rejected on T3). | Phase 2 |
| **P1** | **Phase 2 / Cost** | ~~**Batch Stage 5 & Tune Transcript Reuse / Thinking**~~ | **Done (Phase 2, `e09bc7f`)**: `ExtractionPipeline.run_batch()` batches `TRANSCRIBE`/`STRUCTURE`/`CONSISTENCY`, `ledger.json` serializes `is_batch`, transcript reuse threshold tuned to `0.80`, and `gemini-4-hydrogen` thinking budgets calibrated (`LOW_BUDGET = 0`), reducing T3 spend by 63.8% (`$3.16` → `$1.14`) and `d04` spend by 24.6% (`$8.34` → `$6.29`). | Phase 2 |
| **P1** | **Phase 2 / Grouping** | ~~**Auto-Split Multi-Recipe Pages in Headless Mode**~~ | **Done (Phase 2, `e09bc7f`)**: `build_auto_approvals()` materializes `proposed_regions` / `visible_titles` for `contains_multiple_recipes` pages when `auto_approve=True` with `target_recipe_label` focus. | Phase 2 |
| **P1** | **Quality** | **d04 Same-Stock False Split Reduction** *(Phase 3 uplift shipped)* | Phase 3 (`2b31ff4`) reduced `d04` false-split rate from `0.5938` (`honest_v1` `0.5664`) to **`0.4609`** and lifted B-Cubed F1 to **`0.8620`** (`ARI` `0.6977`, `Exact Cluster Acc` `0.6207`, `0.0000` false merges, `$6.91` batch). Further link-model calibration on large multi-card chains can reduce the remaining ~`0.46` splits. | Phase 3 / Sprint 1 |
| **P1** | **Evals** | ~~**Modern T3 (1900s+): user spot-check & certify baseline**~~ | **Done (Phase 3)**: 10/49 (`20.4%`) spot-check verdicts applied into `evals/vault/t3.gt.enc`; `phase3b_t3_batch` recovered `37/37` scored recipes (`0` omitted) and completed 57-item manual review via Eval Curation Studio. | Phase 3 |
| **P1** | **Phase 4 / Quality** | ~~**T3 2-Card False Splits, Non-Recipe Reject & Capture Wiring**~~ | **Done (Phase 4)**: Resolved 5/5 Bucket C targets (`r001`/`r002`/`r018`/`r044` + `bd5285054bf6.jpg`), lifting T3 B-Cubed F1 to `0.9873`, ARI to `0.9517`, Recipe Set Exact to `37/37` (`1.0000`), and Distractor Rejection to `1.0000` (`$1.6718`, `193` calls). | Phase 4 |
| **P1** | **Phase 5 / Evals** | **Real User Family Cards (T4) & Real-Card Calibration Deck** | Onboard user's real family recipe captures via Eval Curation Studio (`--tab builder`) into held-out **T4** (`evals/vault/t4.gt.enc`) plus a separate non-`T1..T4` real-card calibration deck to combine with `T0` CardForge for honest `ECE` / `link_ood` calibration. | Phase 5 |
| **P2** | **Reliability** | **`INVALID_RESPONSE` Resiliency** | Handle rare model empty/whitespace responses (`INVALID_RESPONSE`) that survive the WP-UP4 retries. | Sprint 2 |
| **P2** | **Product** | ~~**Multi-recipe images**~~ *(Phase 1 & 2 done)* | Wave 4 delivered `CardRegion` (`bbox`) cropping, `MultiRecipeSplitModal`, cropped exports, and PDF XObject dedup; Phase 2 delivered headless auto-splitting. | Phase 1 / 2 |
| **P4** | **Extraction (optional)** | **Antique manuscript handling (archived T3A)** | Optional low-priority use case: title CER / paleography / calibration on 17th-century manuscripts (T3A title CER `0.4840` matched / `0.5665` e2e, `ece_all` `0.2844`). Out of product scope (1900s+). | Backlog |
| **P2** | **Test Hygiene** | ~~**Platform & Environmental Test Failures**~~ | **Done (WP-CI2, 2026-10-16)**: the 14 known failures plus the CI-only vault/font failures are fixed (see 3.1.4). | Sprint 2 |
| **P3** | **Architecture** | **CardForge Standalone Repository Split** | Split `cardforge/` out of the mono-repo into its own independent repository (`recipeboxer/cardforge`) per Decision D8. | Sprint 3 |
| **P3** | **Cloud Integration** | **Official Google Cloud OAuth Provisioning & Fallback Deprecation** | Provision official GCP project with OAuth 2.0 Web Client for Docs/Drive scopes, embed public Client ID, and deprecate manual token entry drawer. | Sprint 3 |

---

### 3.1 Deep-Dive on Active Engineering Items

#### 3.1.1 The `d04` Same-Stock False Split Problem (Top Quality Item)
- **Background**: In `honest_v1.json`, the 319-card homogeneous deck `d04` successfully ran in $O(N \cdot k)$ with zero false merges, but exhibited a **0.5664 false split rate** (`B-Cubed F1` `0.8264`). Phase 2 (`evals/reports/phase2_t1_d04_batch/`, `829` batch calls, `$6.29`) improved extraction (`Ingredient F1` `0.8142` vs `0.7285`) but left `false_split_rate` at `0.5938` (`B-Cubed F1` `0.8179`).
- **Phase 3 Uplift (`2b31ff4`, `evals/reports/phase3_t1_d04_batch/`, `857` batch calls, `$6.91`)**: Error analysis identified label-prefixed quote-validation penalties (`19` false `UNVERIFIED_QUOTE` warnings), missing `full_transcript` & prior-face `chain_context` in multimodal `SetVerifier` calls, reverse negative-edge poisoning on continuation anchors, un-weighted staples in `content_xref`, and low Pass-2 chain-tail rescue caps. Fixing these dropped `false_split_rate` to **`0.4609`**, lifted `B-Cubed F1` to **`0.8620`** (`ARI` `0.6977`, `Exact Cluster Acc` `0.6207`, `0.0000` false merges), and improved e2e extraction (`Ingredient F1` `0.8240`, `Direction F1` `0.8162`, `Omission Rate` `0.2292`, `ece_all` `0.0498`).
- **Remaining Opportunity**: Investigate refitting `link`/`multi` models for `N >= 250` homogeneous decks and improving candidate retrieval for 4–5 card sequences with title-less continuation faces.

#### 3.1.2 Modern T3 Set & `INVALID_RESPONSE` (antique set archived as T3A)
- **Re-scope (WP-T3A, 2026-10-16)**: the product targets recipes from the **1900s onward**. The antique 17th-century manuscript corpus (Folger/Wellcome) was deactivated and moved to the archived opt-in tier **T3A** (`evals/corpora/archive/t3_antique/`, `evals/vault/archive/t3a.gt.enc`). T3 is now "real-world modern (1900s+), pending user spot-check".
- **Progress (T3)**: (1) ~~import the modern set~~ **done (WP-T3I, 2026-10-16)**: 50 images in `evals/corpora/t3/d01/`, 49 groups (48 non-excluded groups drafted), grouping/layout/era/famous/memorization flags encrypted in `evals/vault/t3.gt.enc`. (2) ~~draft verbatim + structured GT + memorization audit~~ **done (Phase 2, 2026-12-17)**: drafted all 48 scored recipes from images (`draft_structured --from-images`, `gemini-4-neon`), ran `memorization_probe` (`48/49` probed, `11` flagged `>= 0.65`, leaving `37` scored gold recipes after `12` exclusions), generated the mandatory ≥20% spot-check package (`~/.cache/rb_t3_spotcheck`, `10/48` recipes), and scored a provisional extraction baseline (`evals/reports/phase2_t3_batch/score_report_provisional_text_gt/`). (3) **Next**: complete the user ≥20% spot-check review and certify the modern-T3 baseline. Procedure: `docs/EVALS.md` §8.1.
- **Historical numbers below refer to T3A** (the `honest_v0`/`honest_v1` "T3" columns). Antique handling is kept only as an optional low-priority use case (P4):
  - Title CER remains high (`0.4840` matched / `0.5665` end-to-end) due to archaic orthography, idiosyncratic headings, and dense multi-recipe manuscript pages.
  - Direction F1 (`0.5102` e2e) and Ingredient F1 (`0.6279` e2e) lag behind modern card decks.
- **Occasional `INVALID_RESPONSE`**: T3 recorded one stage failure (`n_stage_failures = 1`) due to Gemini returning an empty or whitespace-only response on an unreadable archival image. While WP-UP4 introduced client-level (`MIN_ATTEMPTS_ON_EMPTY = 2`) and stage-level (`generate_with_empty_retry`) retries, persistent empty responses still raise `INVALID_RESPONSE`.
- **Action Plan**: `INVALID_RESPONSE` fallback handling stays on the backlog (P2). Manuscript paleography prompt tuning is optional/low priority (P4, T3A only).

#### 3.1.3 Archived T3A Recipe Calibration (ECE 0.28) — optional, low priority
- **ECE Under-Calibration**: On the antique set (then "T3", now T3A), `ece_all` is `0.2844` (`ece_matched` is `0.3386`), with mean predicted confidence (`0.1539`) significantly under-rating actual extraction accuracy (`0.2800`). The recipe-confidence model (fitted on modern CardForge synthetic decks) lacks calibration for out-of-distribution archival layouts.
- **Action Plan**: No action planned (out of product scope). Recipe calibration will be re-assessed on the modern T3 set once it has been run.

#### 3.1.4 Remediation of Known Platform & Environmental Test Failures — done (WP-CI2, 2026-10-16)
The 14 previously known failures and the CI-only failures (GitHub Actions run 38836533784) are fixed:
- **6 Windows-path ZipSlip tests**: a real gap, fixed in production. `.recipeboxer` extraction now validates member
  paths portably on every OS (backslash = separator; drive-letter, UNC and above-root `..` paths rejected; manifest
  `archive_path`s validated the same way; imported asset filenames reduced to a basename).
- **7 headless tkinter tests**: tests now install a fake `tkinter` layer; without a display or tkinter the endpoint
  returns `success=false` with `error="GUI subsystem unavailable: ..."`.
- **`test_setup_sh_fails_when_no_compatible_python`**: test isolation bug (`PATH=...:/bin:/usr/bin` leaked the host's
  real `python3.1x`); the committed `setup.sh` is correct.
- **CI-only**: maintainer-only T3A vault tests skip without an age identity; cardforge declares `fonttools` and its
  raster fallback now detects visible `.notdef` glyphs.
- **CI workflow hygiene**: `eval-run.yml` has no push-to-`main` trigger (live evals only via `workflow_dispatch` or
  the `run-eval` label, behind `eval-live`); `ci.yml` skips docs-only changes; runners pinned to `ubuntu-24.04`;
  `checkout`/`setup-python`/`setup-node` on Node 24 majors. See `docs/CI.md`.

#### 3.1.5 CardForge Independent Repository Split (Decision D8)
- **Background**: Decoupled in WP-V2 into top-level directory [`cardforge/`](../cardforge/) with independent `pyproject.toml` and tests. Static invariants guarantee `recipeboxer` never imports `cardforge`.
- **Plan**: Extract `cardforge` into its own standalone Git repository (`recipeboxer/cardforge`) with independent packaging and distribution. `evals/` will consume CardForge via standard package dependency.

#### 3.1.6 Official Google Cloud OAuth Provisioning & Fallback Deprecation (Phase 10)
- **Official Google Cloud Project Setup**: Provision a dedicated, zero-cost Google Cloud project for RecipeBoxer. Enable Google Docs API and Google Drive API (`drive.file` and `documents` scopes).
- **OAuth 2.0 Web Client Configuration**: Register an OAuth 2.0 Client ID with authorized JavaScript origins for local development (`http://localhost:8000`, `http://127.0.0.1:8000`). Submit OAuth consent screen for verification.
- **Repository Configuration**: Embed the official public Client ID into `frontend/.env.production` and default client configuration (`VITE_GOOGLE_CLIENT_ID`) for zero-friction distribution.
- **Fallback Deprecation & UI Cleanup**: Retire the manual token input drawer from `GoogleDocsPreview.tsx` once official OAuth is operational, while preserving environment variable overrides for custom hosted domains.

---

## 4. Deferred: Maintainer Setup (User-Owned, Out of Current Scope)

This section provides complete, self-contained instructions for provisioning repository secrets and multi-recipient encryption keys when setting up automated CI scoring on GitHub. For full architectural details, see [**`docs/CI.md`**](CI.md).

### 4.1 Two-Workflow Split Architecture

To evaluate untrusted pull request code without exposing secrets or leaking answer keys, RecipeBoxer uses two separated GitHub Actions workflows:

1. **`eval-run.yml` (Untrusted PR Execution)**:
   - Triggers on PRs when a maintainer applies the `run-eval` label.
   - Gated behind the `eval-live` GitHub environment requiring maintainer approval.
   - Executes the System Under Test (SUT) on public Tier 1 images.
   - Uses only the `CI_GEMINI_API_KEY` secret.
   - Has **NO access** to vault decryption keys or ground truth.
   - Uploads SUT predictions as an artifact (`sut-outputs`).
2. **`eval-score.yml` (Trusted Scorer Execution)**:
   - Triggers automatically via `workflow_run` on completion of `eval-run`.
   - Runs **exclusively on the trusted `main` branch** (untrusted PR code is never checked out or executed).
   - Mounts the `CI_AGE_IDENTITY` secret outside the workspace.
   - Decrypts `evals/vault/t1.gt.enc`, scores predictions with the Hungarian metric evaluator, and posts an aggregate score comment on the PR (rate-limited to $\le 10$ runs per PR per 24 hours).

### 4.2 Step-by-Step Provisioning Guide

Follow these steps to configure GitHub Actions secrets:

#### Step 1: Generate the CI Age Keypair
Run the vault key generation tool outside the repository workspace:
```bash
python -m evals.vault keygen --out /tmp/recipeboxer_ci_age.key
```
This prints the public key (`age1...`) and writes the private identity (`AGE-SECRET-KEY-1...`) to `/tmp/recipeboxer_ci_age.key` with mode 600.

#### Step 2: Add Public Key to Recipients & Rekey Vault
Add the public key from Step 1 to `evals/vault/recipients.txt` and re-encrypt the vault archives using your existing maintainer key:
```bash
# Add recipient public key
python -m evals.vault add-recipient <PUBLIC_KEY_FROM_STEP_1>

# Rekey vault archives
python -m evals.vault rekey evals/vault
```
Commit and push the updated recipient list and `.enc` files:
```bash
git add evals/vault/recipients.txt evals/vault/*.gt.enc
git commit -m "chore(evals): add CI age public key to vault recipients"
```

#### Step 3: Configure `CI_AGE_IDENTITY` Secret
1. In your GitHub repository, go to **Settings** > **Secrets and variables** > **Actions**.
2. Click **New repository secret**.
3. Name: `CI_AGE_IDENTITY`.
4. Secret: Paste the entire content of `/tmp/recipeboxer_ci_age.key` (including `AGE-SECRET-KEY-1...`).
5. Securely delete the temporary key file:
   ```bash
   shred -u /tmp/recipeboxer_ci_age.key 2>/dev/null || rm -f /tmp/recipeboxer_ci_age.key
   ```

#### Step 4: Create the `eval-live` GitHub Environment
1. In repository settings, navigate to **Settings** > **Environments**.
2. Click **New environment** and enter name: `eval-live`.
3. Under **Deployment protection rules**, check **Required reviewers** and add authorized maintainers who must approve PR live runs.

#### Step 5: Provision `CI_GEMINI_API_KEY` with Provider Spend Cap
1. In Google AI Studio or Google Cloud Console, generate a dedicated API key named `recipeboxer-ci-live`.
2. Set a provider-side monthly budget cap (e.g. $10.00–$20.00) with billing alert notifications.
3. In GitHub, go to **Settings** > **Environments** > **eval-live** > **Add secret**.
4. Name: `CI_GEMINI_API_KEY`, Secret: Paste the dedicated API key.

#### Step 6: Create the `run-eval` PR Label
1. In GitHub, go to **Pull requests** > **Labels** > **New label**.
2. Name: `run-eval`.
3. Description: `Triggers live SUT evaluation run in CI (requires maintainer review)`.
4. Color: `#0E8A16` (green).

---

## 5. Waiting on User Input

The following items require maintainer action or data input before they can proceed:

### 5.1 ~~Tier T3 Ground-Truth 20% Spot-Check~~ — WAIVED (2026-10-16)
- **Decision**: The 20% spot-check of the antique set (`r001`, `r004`, `r009`, `r021`, `r024`) is **waived**. The user looked at the spot-check package, judged the decoding "quite good overall", and declined to give line-level corrections because the antique 17th-century set is out of product scope (recipes from the 1900s onward). The set is archived as opt-in tier **T3A**; its structured GT stays `drafted_unreviewed` (WP-T3A).
- **Follow-up**: The modern (1900s+) T3 set is imported (WP-T3I). Its image-drafted GT gets its own spot-check, which is mandatory and not waivable, once the GT is drafted (see §3.1.2).

### 5.2 Tier T4 Real User Photo Intake (Family Collections)
- **Scope**: Genuine family recipe collections photographed under everyday home and kitchen lighting conditions.
- **Guidelines**: 10–20 recipes with at least 5 multi-card sets (front/back or multi-card chains). Follow the step-by-step preparation and formatting instructions in [**`evals/INTAKE.md`**](../evals/INTAKE.md).
- **Execution**: Run the intake tool with `--dry-run` first, then ingest:
  ```bash
  python -m evals.intake_real --photos /path/to/photos --transcriptions /path/to/transcriptions --deck-id d01 --tier T4
  ```
  The intake tool automatically strips GPS coordinates and device serials, retains capture timestamps, assigns opaque 12-hex IDs, and encrypts answers directly into `evals/vault/t4.gt.enc`.
- **Privacy Policy & Key Recommendation**: Maintainers should provision a dedicated **paid Gemini API key with a billing spend cap** in Google AI Studio when processing personal family collections. Google's Terms of Service for paid tier usage prohibit user data from being utilized for model training, whereas free-tier usage permits training data logging.
