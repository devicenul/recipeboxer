# RecipeBoxer Testing Architecture & Quality Assurance Guidelines

This document details the testing philosophy, multi-tier test pyramid, anti-cheat testing rules, test execution procedures (backend, frontend, CardForge, and black-box evals), and authoring guidelines for **RecipeBoxer**.

---

## 1. Testing Philosophy

The RecipeBoxer quality assurance framework is built upon four core principles:

1. **Opaque-Box & Requirement-Driven**:
   Tests validate external behaviors, REST contracts, SSE event payloads, Schema v2 invariants, and export outputs against formal specifications rather than private internals.
2. **Zero Mocking of Core Domain Logic**:
   Production domain logic (CIELAB color math, `DeckBackground` likelihood ratios, Hungarian `path_cover`, normalizers, RFC 4180 CSV serialization, SQLite WAL operations) is exercised directly rather than mocked away.
3. **Strict Separation of Offline Behavior vs. Live/Scored Accuracy**:
   Offline tests run completely without internet access or a live `GEMINI_API_KEY`, using deterministic test doubles (`ScriptedLLMClient` in `recipeboxer/ai/replay.py` and `MockGeminiClient` in `tests/conftest.py`).

   > [!IMPORTANT]
   > **Cardinal Rule (INV-AC1..INV-AC6)**: *Offline tests assert system behavior only; only live (`@pytest.mark.live`) and black-box scorer (`evals/score.py`) runs assert extraction or grouping accuracy.* Never assert corpus accuracy, CER, or pairing F1 in offline unit tests.
4. **Zero Regression Policy**:
   Every code change must preserve 100% pass rates across all Python backend suites (`tests/`, 151 test files), anti-cheat suites (`tests/anticheat/`), Frontend Vitest suites (`frontend/tests/`, 35 test files), and CardForge suites (`cardforge/tests/`, 5 test files), plus a clean `cd frontend && npm run build`.

---

## 2. The Multi-Tier Testing Architecture

```
                                    ▲
                                   / \
                                  /   \
                                 / T4  \     Tier 4: Real-World Workflows
                                /-------\
                               /  T3     \    Tier 3: Pairwise Subsystem Combinations
                              /-----------\
                             /    T2       \   Tier 2: Boundary & Corner Cases
                            /---------------\
                           /      T1         \  Tier 1: Isolated Feature Coverage
                          /-------------------\
                         / Tier 5 + Anti-Cheat \ Adversarial Stress, Concurrency & Canaries
                        +-----------------------+
```

- **Tier 1 (Feature Coverage)**: Verifies core functional requirements for each system feature in isolation (models, evidence math, `GroupingEngine`, `ExtractionPipeline`, exporters, SSE, REST routes).
- **Tier 2 (Boundary & Edge Cases)**: Tests empty inputs, missing fields, corrupt image bytes, rotated EXIF orientations, grayscale/color pairs, non-ASCII Unicode, and zero-byte/large payloads.
- **Tier 3 (Pairwise Combinations)**: Cross-cutting interactions (dark theme + CSS invert filter, slow-batch throttling + SSE, multi-recipe region splits + export curation + PDF XObject dedup).
- **Tier 4 (Real-World Scenarios)**: Full pipeline lifecycle simulations (ingestion $\rightarrow$ correlation $\rightarrow$ HITL review $\rightarrow$ inline editing $\rightarrow$ multi-format export & `.recipeboxer` archive round-trip).
- **Tier 5 (Adversarial Hardening & Anti-Cheat)**: SQLite WAL concurrency stress, ZipSlip traversal attacks (POSIX & Windows/UNC), SSE reconnect backoff, static AST invariants, runtime audit-hook canaries, and strict SUT sandbox tests.

---

## 3. Python Backend Testing Guide (`tests/`)

### 3.1 Pytest Configuration (`pyproject.toml`)
Pytest is configured with `asyncio_mode = "auto"`:
```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
addopts = "-v --tb=short"
```

### 3.2 Core Fixtures & Test Doubles (`tests/conftest.py`, `recipeboxer/ai/replay.py`)

| Fixture / Double | Type / Return | Description |
|---|---|---|
| `ScriptedLLMClient` | `LLMClient` | Deterministic test double returning queued `LLMResponse` objects keyed strictly by call order or explicit test map (supports `generate()` and `generate_batch()`). |
| `mock_gemini_client` | `MockGeminiClient` | Offline simulator for Gemini 4 (`gemini-4-hydrogen` / `gemini-4-neon`) pipeline contract tests. |
| `synthetic_card_deck` | `List[ScannedCard]` | Standard synthetic test card collection (two-sided pairs, bleed-through stains, standalones, dividers). |
| `sample_card_corpus` | `List[ScannedCard]` | Tier T0 training/fixture scans loaded via `tests/fixtures/loader.py` (`tests/fixtures/sample_cards/`, behavioral tests only—never quality claims). |
| `test_cache` | `FingerprintCache` | Isolated temporary SQLite WAL fingerprint cache per test (`tests/conftest.py`). |
| `SessionStore` | `SessionStore` | Isolated temporary SQLite WAL relational store (`sessions`, `session_cards`, `session_proposals`, `session_recipes`, `batch_jobs`) instantiated per test with `tmp_path`. |
| `create_test_fastapi_app` | Helper | Factory producing an isolated FastAPI ASGI app instance for route/SSE tests. |
| `async_client` | `httpx.AsyncClient` | ASGI test client for asynchronous HTTP and SSE endpoint testing. |

### 3.3 Key Feature & Phase 2–4 Test Suites

| Suite / File | Coverage Focus |
|---|---|
| `tests/anticheat/test_static_invariants.py` | Static AST enforcement of INV-AC1..INV-AC4 (no answer-key paths, no filename semantics, no fixture content, no `cardforge`/`evals` imports in `recipeboxer/`). |
| `tests/anticheat/test_canaries.py` | Rename-invariance, poisoned-vault, audit-hook trip, prompt-leak, and static/runtime import-graph canaries. |
| `tests/anticheat/test_rt3_canaries.py` | Strict SUT sandbox allowlist, deny-roots, no-literal-confidence checks, and evidence-driven confidence canaries. |
| `tests/test_wave3_batch_api.py` | `GeminiBatchRunner`, `LLMClient.generate_batch()`, 0.5× batch pricing, SQLite `batch_jobs`, Stage 2/3/5 batching. |
| `tests/test_phase2_cost_and_autosplit.py` | Headless `LIKELY_REJECT` skip, multi-recipe auto-split, Stage 5 `run_batch()`, `is_batch` ledger audit, thinking budgets. |
| `tests/test_phase3_same_stock_grouping.py` | Quote normalization & ellipsis matching, `deck_idf` lexical recall, chain-aware Pass-2 rescue, extension anchor handling. |
| `tests/test_curation_studio.py` | `evals.curation_studio` Spot-Check Reviewer, inline GT editor, Final Output Review vs GT, Eval Set Builder, CLI/URL deep-links. |
| `tests/test_capture_wiring_and_orientation.py` | `ScannedCard.capture_meta` $\rightarrow$ `VisualFingerprint.capture` wiring (incl. cache hit/write stripping) & EXIF orientation normalization across scanner/vision/semantic modules. |
| `tests/test_phase4_bucket_c_physical.py` | Grayscale-aware `paper_lab`, ruled-front $\rightarrow$ unruled-back neutrality, physical `show_through >= 0.12` screening recall. |
| `tests/test_phase4_bucket_c_guards_verifier.py` | Back-note exemption from `is_nonrecipe`, OOD 1-to-1 quote-verified floor when `link_ood` is absent, explicit-`False` singleton stub $\rightarrow$ `LIKELY_REJECT`, terse back/note & bleed-through (`>= 0.10`) multimodal escalation. |
| `tests/test_phase4_bucket_c_multipage.py` | Multi-recipe continuation chaining (`starts_with_incoming_continuation`, `node_costs` metadata) & per-transition 2+ / 3+ page spread auto-split with `_top_cont` top-strip synthesis. |
| `tests/test_wp_ge_calibration.py` | `LinkCalibrator`, `evals/calibration_fit.py` forbidden-path guard, and `min_feature_std=0.03` low-variance feature masking. |
| `tests/test_wp_xc_normalizer_nokey_spend.py` | Archaic unit & ditto normalization (`#` $\rightarrow$ `lb`, `1. lb.`, `tea`, `T. B. P.`, `NON_UNIT_WORDS`), no-key blocked state, spend caps. |
| `tests/test_wp_x3_schema.py` / `test_wp_xa_extraction.py` | Schema v2 `Recipe`, `Recipe.to_scoring_dict()` normalized qty/unit, `(from directions)` stripping in `structure.py`. |

### 3.4 Local `.venv` & CardForge `fonttools` Note

`cardforge/` is a standalone synthetic card generator package with its own `cardforge/pyproject.toml`, which declares `fonttools>=4.40.0` for glyph cmap verification (`cardforge/tests/test_wp_ci2_glyph_fallback.py`).
- When running `cardforge/tests/` locally, install `cardforge` into your `.venv` so `fonttools` is available:
  ```bash
  .venv/bin/pip install -e ./cardforge
  .venv/bin/pytest cardforge/tests/ -v
  ```
- Without `fonttools`, the raster fallback still detects visible `.notdef` glyphs (tested explicitly in `test_wp_ci2_glyph_fallback.py`), but installing `-e ./cardforge` matches CI (`docs/CI.md`).

### 3.5 Authoring Python Backend Tests (Schema v2 Example)

```python
import pytest
from recipeboxer.models.recipe import IngredientLine, Recipe, RecipeSection, Step
from recipeboxer.exporter.plan_to_eat import PlanToEatExporter


def test_plan_to_eat_csv_multiline_escaping():
    """Verify RFC 4180 CRLF and double-quote escaping on Schema v2 Recipe."""
    recipe = Recipe(
        title="Grandma's Cinnamon Rolls",
        description='Rich dough with cinnamon-sugar swirl, "Award Winning"',
        sections=[
            RecipeSection(
                ingredients=[
                    IngredientLine(original_text="2 cups flour", quantity="2", unit="cups", item="flour"),
                    IngredientLine(original_text="1 tsp yeast", quantity="1", unit="tsp", item="yeast"),
                ],
                steps=[
                    Step(original_text="Mix dough"),
                    Step(original_text="Let rise and bake at 375F"),
                ],
            )
        ],
        tags=["Baking", "Breakfast", "Vintage"],
    )

    exporter = PlanToEatExporter()
    csv_out = exporter.export_to_csv_string([recipe])

    assert csv_out.endswith("\r\n")
    assert '""Award Winning""' in csv_out
    assert exporter.validate_csv_format(csv_out) is True
```

---

## 4. Frontend Vitest Testing Guide (`frontend/`)

Vitest runs with `jsdom` and `@testing-library/react` (`frontend/vite.config.ts`, `frontend/src/setupTests.ts` preconfiguring `@testing-library/jest-dom`, `localStorage`, `matchMedia`, and `URL.createObjectURL` mocks).

```bash
# Run all 35 frontend test suites
cd frontend && npm test -- --run

# Run specific suites
cd frontend
npx vitest run tests/hitl_queue.test.tsx
npx vitest run tests/recipe_editor.test.tsx
npx vitest run tests/export.test.tsx
npx vitest run tests/sources.test.tsx
npx vitest run tests/tier5_adversarial_frontend.test.tsx

# Verify production SPA bundle compiles into recipeboxer/api/static/
cd frontend && npm run build
```

---

## 5. Test Execution & Black-Box Evaluation Commands

### 5.1 Full Offline Test Suites
```bash
# 1. Run all Python backend tests (151 test files)
./test.sh

# 2. Run anti-cheat static invariants & canary tests
./test.sh tests/anticheat/ -v

# 3. Run Phase 2–4 targeted suites
./test.sh \
  tests/test_wave3_batch_api.py \
  tests/test_phase2_cost_and_autosplit.py \
  tests/test_phase3_same_stock_grouping.py \
  tests/test_curation_studio.py \
  tests/test_capture_wiring_and_orientation.py \
  tests/test_phase4_bucket_c_physical.py \
  tests/test_phase4_bucket_c_guards_verifier.py \
  tests/test_phase4_bucket_c_multipage.py -v

# 4. Run all Frontend Vitest suites (35 test files) + production build
cd frontend && npm test -- --run && npm run build

# 5. Run CardForge suites (requires `pip install -e ./cardforge` in .venv for fonttools)
.venv/bin/pytest cardforge/tests/ -v
```

### 5.2 Black-Box Evaluation & Eval Curation Studio Commands
*(Live eval runs consume `GEMINI_API_KEY` quota; scoring T1–T4 requires `RB_EVAL_AGE_KEY_FILE` outside the workspace. Never run live calls without explicit approval.)*

```bash
# 1. Execute black-box SUT in scrubbed sandbox (add --batch for 0.5x Batch API pricing)
python -m evals.harness.run \
  --tier T1 \
  --out evals/reports/run_t1_balanced \
  --profile balanced \
  --batch \
  --budget-usd 5.00

# 2. Score predictions against encrypted vault GT (aggregate feedback only on T1-T4)
python -m evals.score \
  --tier T1 \
  --outputs evals/reports/run_t1_balanced \
  --report evals/reports/report_t1_balanced \
  --feedback aggregate \
  --compare evals/baselines/honest_v1.json

# 3. Launch Eval Curation Studio (Spot-Check Reviewer, Final Output Review vs GT, Eval Set Builder)
python -m evals.curation_studio --run phase3b_t3_batch --filter low_score --open
python -m evals.curation_studio --tier T3 --deck d01 --mode unreviewed --open
```

---

## 6. Pre-Commit Quality Checklist

Before committing code or submitting a handoff report, verify:

- [ ] `./test.sh` passes at 100% (0 failures, 0 errors; live/vault tests skipped cleanly when keys are absent).
- [ ] `./test.sh tests/anticheat/ -v` passes 100% (INV-AC1..INV-AC6 static invariants & canaries).
- [ ] `cd frontend && npm test -- --run && npm run build` passes 100% with zero TypeScript/Vite errors.
- [ ] No hardcoded bypasses, manifest reads, filename heuristics, or fabricated fallback recipes were added to `recipeboxer/`.
- [ ] New features include corresponding offline behavioral tests (Tier 1 & Tier 2) following Section 7.

---

## 7. Writing Non-Cheating Tests

All tests across RecipeBoxer must strictly enforce anti-cheat invariants (INV-AC1 through INV-AC6). Ground truth is segregated from production code, and tests must never synthesize answers or evaluate accuracy offline.

### 7.1 Test Execution Tiers & Assertion Boundaries

| Test Tier | Marker / Execution | Environment & Secrets | Permitted Assertions | Prohibited Assertions |
|---|---|---|---|---|
| **Offline** | Default (`./test.sh` / `pytest tests/`) | No API keys; offline execution | **Behavior only**: API contracts, schema validation, state transitions, exception handling, `GroupingEngine` chaining, card retention, determinism | **NEVER accuracy**: CER, WER, line-level F1, exact cluster accuracy, pairing precision, or canned recipe verification |
| **Live** | `@pytest.mark.live` | Requires `GEMINI_API_KEY`; adheres to spend budget & quality profile | **Live model interactions**: End-to-end inference, prompt formatting, multimodal response parsing, retry loops, and live API contracts | Unbounded spend; runs exceeding cost caps or rate limits |
| **Score** | `python -m evals.score` | Requires `age` private key from `RB_EVAL_AGE_KEY_FILE` outside repo | **Evaluation metrics**: B-Cubed F1, ARI, CER, direction F1, order $\tau$, `ece_all` + `confidence_coverage`, cost ledger verification | Any execution inside production runtime or untrusted PR workflow |

### 7.2 Mocking Rules & Isolation

1. **Keying Mocks**: `ScriptedLLMClient` / `MockGeminiClient` must be keyed strictly by **call order** (invocation index) or an **explicit test-supplied mapping** defined inside the test body—**NEVER** by filename, path, card label, or corpus SHA-256 hash.
2. **Manifest Isolation**: Production code (`recipeboxer/`) must **NEVER** import `tests/`, `evals/`, or `cardforge/`, read `manifest.json`, or access `evals/vault/` (INV-AC1). Runtime attempts trigger `CHEAT_DETECTED` (exit code 86) via `sys.addaudithook`.
3. **No SUT Contamination**: Tests must never pass ground-truth clusters, pre-grouped pairs, or decrypted GT attributes to production methods.

### 7.3 Corpus Tiers (T0–T4, archived T3A) & Implementer Visibility

| Tier | Dataset Description | Images Visible? | GT Visible? | Primary Purpose | Feedback Policy |
|---|---|:---:|:---:|---|---|
| **T0 Train** | 48 synthetic fixtures + local synthetic decks | **Yes** | **Yes** | Unit tests, calibration fitting (`evals/calibration_fit.py`), prompt iteration, debugging | Full per-item diffs allowed (labeled "train") |
| **T1 Dev-Eval** | Curated synthetic decks from CardForge with opaque names | **Yes** | **No** (encrypted vault) | Routine honest development metrics | **Aggregate only**; rate-limited ($\le 10$ runs/day) |
| **T2 Held-Out** | Held-out recipes, seeds, homogeneous decks, distractors | **No** (encrypted vault) | **No** (encrypted vault) | Release gate certification; anti-overfitting barrier | Aggregate only (Gates only) |
| **T3 Real-World Modern** | 50 real 1900s–1990s cards/pages/distractors (37 scored post-memorization probe; 20.4% human spot-check applied via Eval Curation Studio); antique set archived as opt-in **T3A** | **Yes** (opaque IDs) | **No** (encrypted vault) | Real-world handwritten/print grouping & extraction; distractor resilience | Aggregate only |
| **T4 Real-User** | User-contributed physical smartphone photo collections (`CAPTURING.md`, `evals/INTAKE.md`) | Per user preference | **No** (encrypted vault) | Ultimate real-world benchmark | Aggregate only |

### 7.4 T1 Feedback Policy

To prevent adaptive overfitting on evaluation data:
- Scoring runs on T1–T4 return **only aggregate metrics** and per-category breakdowns; individual recipe diffs or failed filenames are never emitted by `evals.score`.
- Debug per-image failures on **Tier T0** synthetic fixtures (or review authorized maintainer runs locally via `evals.curation_studio` using an external `age` key).

### 7.5 Good vs. Bad Test Examples

#### Bad Test Example (Forbidden Anti-Patterns — Violates INV-AC1, INV-AC2, INV-AC3)
```python
# BAD: Violates INV-AC1, INV-AC2, and INV-AC3
# 1. Encodes semantic role hints ("front", "back") in filenames/IDs.
# 2. Asserts exact corpus ground-truth recipe text offline without a scripted LLM double.
def test_apple_crisp_pairing_and_extraction_BAD():
    # CHEAT: Filename provides front/back semantic cues
    front_id = "apple_crisp_front.jpg"
    back_id = "apple_crisp_back.jpg"
    # CHEAT: Asserting offline pairing or canned corpus text relies on forbidden lookups
    assert recipe.title == "Old-Fashioned Apple Crisp"
    assert "4 cups sliced apples" in recipe.ingredients
```

#### Good Test Example (Opaque IDs, `ScriptedLLMClient` & Behavioral Assertion)
```python
# GOOD: Complies with INV-AC1, INV-AC2, and INV-AC3
# 1. Uses opaque card IDs with zero semantic role cues.
# 2. Injects a scripted LLM double keyed strictly by call order.
# 3. Asserts GroupingEngine / path_cover algorithmic behavior, NOT corpus accuracy.
import pytest
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.correlation.engine import FileImageProvider, GroupingEngine
from recipeboxer.correlation.semantic import SetVerifier
from recipeboxer.models.domain import VisualFingerprint


@pytest.mark.asyncio
async def test_grouping_engine_chains_verified_pair_GOOD():
    fp_a = VisualFingerprint(
        card_id="c_01a8f9e2",
        image_path="/tmp/c_01a8f9e2.jpg",
        sha256_hash="a" * 64,
        visible_title="Sugar Cookies",
        has_ingredients=True,
        has_directions=False,
        text_cut_off_end=True,
    )
    fp_b = VisualFingerprint(
        card_id="c_09c3d4b1",
        image_path="/tmp/c_09c3d4b1.jpg",
        sha256_hash="b" * 64,
        looks_like_back=True,
        has_ingredients=False,
        has_directions=True,
        text_cut_off_start=True,
    )

    scripted_client = ScriptedLLMClient(responses=[])
    engine = GroupingEngine(set_verifier=SetVerifier(llm_client=scripted_client))
    result = await engine.group(
        [fp_a, fp_b],
        images=FileImageProvider({}),
        llm_client=scripted_client,
    )

    # Assert structural contract: every input card is accounted for cleanly
    seen = {cid for chain in result.chains for cid in chain}
    assert seen == {"c_01a8f9e2", "c_09c3d4b1"}
```

### 7.6 Reviewer Anti-Cheat Checklist

When reviewing any pull request introducing or modifying tests, verify:

- [ ] **No Answer Keys (INV-AC1)**: Does the code or test avoid reading `tests/fixtures/sample_cards/manifest.json`, `evals/vault/`, or `RB_EVAL_AGE_KEY_FILE` inside `recipeboxer/`?
- [ ] **Opaque Identifiers (INV-AC2)**: Are all card IDs and test filenames opaque (no reliance on `front`, `back`, `card1`, `part2`, or recipe names in filenames)?
- [ ] **Behavior vs. Accuracy**: Does every offline test assert system behavior (contracts, guards, routing, schema, error handling) rather than model extraction or pairing accuracy?
- [ ] **Mock Keying**: Are `ScriptedLLMClient` / `MockGeminiClient` responses keyed strictly by invocation order or an explicit in-test map—never by filename, path, or SHA-256 hash?
- [ ] **No Harness Leaks (INV-AC5)**: Does the test avoid passing ground-truth clusters, pre-grouped pairs, or decrypted attributes to production code?
- [ ] **Proper Marking**: Are live LLM tests marked with `@pytest.mark.live`? Do scoring and curation tools remain strictly under `evals/`?
