# Contributing to RecipeBoxer

Thanks for contributing to RecipeBoxer. This guide covers local dev setup, how our three test tiers work, the anti-cheat rules that keep our benchmarks honest, what you can run locally vs. in CI, and how PR evaluation is isolated for security.

For product overview and end-user installation, see [README.md](README.md).

---

## 1. Development Setup

RecipeBoxer is a Python 3.10+ backend (FastAPI, SQLite WAL, Pydantic v2, Google Gemini SDK) paired with a React 18 / TypeScript frontend (Vite, TailwindCSS).

### Quick Dev Bootstrap

```bash
# 1. Create .venv, install requirements + dev deps + editable package, and build the UI
./setup.sh

# 2. Run the offline backend test suite
./test.sh

# 3. Install frontend deps and run frontend unit tests
cd frontend && npm ci && npm test
```

On Windows PowerShell, use `.\setup.ps1` and `.\test.ps1` for steps 1–2.

### Frontend Static Bundle (`recipeboxer/api/static/`)

- The compiled React SPA lives in `recipeboxer/api/static/`, which is **gitignored** and built on demand.
- `./setup.sh` builds it automatically if `npm` is installed and `recipeboxer/api/static/index.html` is missing.
- When iterating on frontend code, run `cd frontend && npm run build` to refresh the bundle served by FastAPI, or `npm run dev` for Vite hot reload.

### Note on Shared / Non-Symlink Filesystems

If your workspace sits on a filesystem that blocks symlinks or has heavy FUSE overhead (such as Android shared storage or similar virtiofs/FUSE mounts), `setup.sh` automatically detects this and places the virtualenv and `PYTHONPYCACHEPREFIX` under `$HOME/.cache/projects/<repo>-<hash>/`, creating lightweight wrapper scripts in `.venv/bin/` so `./run.sh` and `./test.sh` continue to work normally.

### Dependency Licenses

All new Python or npm dependencies must use GPLv3-compatible open-source licenses (MIT, BSD-2/3-Clause, Apache-2.0, ISC, PSF-2.0, MPL-2.0, GPLv3, or Public Domain/CC0). See Invariant 8 in [_agents/INVARIANTS.md](_agents/INVARIANTS.md).

---

## 2. The Three Test Tiers

Tests in `tests/` are organized into three operational tiers:

| Tier | How to Run | Requirements | What It Covers |
|---|---|---|---|
| **`offline`** | `./test.sh` (or `pytest tests -m "not live and not score"`) | None (no network, no API key) | Deterministic unit, integration, exporter, and anti-cheat tests using `ScriptedLLMClient` doubles. An `autouse` fixture strips any local `GEMINI_API_KEY` so offline runs stay strictly hermetic. |
| **`live`** | `pytest tests -m live` | `GEMINI_API_KEY` | Real Gemini API calls checking live integration and accuracy within budget bounds. Skipped automatically when no usable API key is present. |
| **`score`** | `pytest tests -m score` | `RB_EVAL_AGE_KEY_FILE` (or `~/.config/recipeboxer/age.key`) | Scorer tests that decrypt ground-truth vaults. Skipped locally unless you hold a maintainer `age` identity; runs in trusted CI. |

To run the same offline verification that runs on every PR:

```bash
./test.sh tests/anticheat -q -p no:randomly
./test.sh tests cardforge/tests -q -p no:randomly
cd frontend && npm test
```

See [_agents/TESTING_GUIDELINES.md](_agents/TESTING_GUIDELINES.md) and [docs/TEST_INFRA.md](docs/TEST_INFRA.md) for test patterns and double conventions.

---

## 3. Anti-Cheat Rules (`INV-AC1`–`INV-AC6`)

An earlier audit found shortcuts in the codebase—manifest lookups, filename parsing, and canned fallback recipes—that inflated benchmark scores without actually reading card images. To make sure every number we report reflects real vision and reasoning on unseen family cards, production code under `recipeboxer/` must obey six rules enforced by AST checks (`tests/anticheat/test_static_invariants.py`) and runtime canaries (`tests/anticheat/test_canaries.py`):

1. **`INV-AC1` — No Answer Key:** Production code under `recipeboxer/` may never read `tests/`, `evals/`, test manifests, encrypted `.gt.enc` vaults, or `age` identity keys. *Why:* Prevents the pipeline from peeking at ground truth instead of analyzing images.
2. **`INV-AC2` — No Filename Meaning:** Card filenames and IDs are strictly opaque (`secrets.token_hex(6)`). Never check substrings, patterns, or regexes like `front`, `back`, `card1`, or category codes on filenames; only natural sort order may be used as a capture-sequence prior. *Why:* Real user uploads are named `IMG_4821.jpg`, not `grandma_pie_back.jpg`.
3. **`INV-AC3` — No Corpus Content:** Never embed ground-truth recipe titles, distinctive recipe text, or 64-hex corpus image SHA-256 hashes as literals in `recipeboxer/`. *Why:* Eliminates memorized lookups masquerading as extraction.
4. **`INV-AC4` — No Silent Fabrication:** When a model call fails or an API key is missing, emit a typed `StageFailure` and route it to the Human-in-the-Loop queue. Never fall back to placeholder or canned recipes. *Why:* Users need honest errors and review items, not hallucinated ingredients.
5. **`INV-AC5` — Black-Box Evals:** Evaluation runs execute the production CLI (`recipeboxer analyze`) in an isolated subprocess with scrubbed env vars and a `sys.addaudithook` sandbox (exits `86` with `CHEAT_DETECTED` on unauthorized reads). Ground truth is decrypted only afterward by `evals/score.py`. *Why:* Guarantees the system under test has zero runtime access to answers.
6. **`INV-AC6` — LLM Required:** Multimodal LLM inference is mandatory for transcription and extraction. Without a valid API key, the app enters a blocked onboarding state; local OCR is only an assistive signal, never a fallback extractor. *Why:* Keeps offline tests honest about model dependencies and real API costs.

Full formal specifications live in [_agents/INVARIANTS.md](_agents/INVARIANTS.md) and [docs/EVALS.md](docs/EVALS.md).

---

## 4. What You Can Run Locally

Evaluation datasets are tiered so contributors can iterate quickly without exposing held-out ground truth (see [docs/EVALS.md](docs/EVALS.md)):

- **Tier T0 (Sample Fixtures — Full Local Access):** 48 synthetic cards in `tests/fixtures/sample_cards/` with a plaintext `manifest.json`. Use T0 for unit tests, pipeline debugging, prompt iteration, and detailed per-item diffs.
- **Tier T1 (Dev-Eval Images — Run Locally, Score in CI):** Public evaluation images in `evals/corpora/t1/`. You can run the production pipeline locally on T1 images using your own `GEMINI_API_KEY` to inspect behavior and catch regressions, **but you cannot compute official scores locally**: T1 ground truth is `age`-encrypted in `evals/vault/t1.gt.enc`, and only maintainers and CI hold the decryption key.
- **Tiers T2–T4 (Held-Out & Real-World):** Encrypted held-out and real-world benchmarks reserved for release gating and maintainer evaluation.

---

## 5. CI & Two-Workflow Evaluation Security

Regular CI (`.github/workflows/ci.yml`) runs automatically on pushes and pull requests (skipping docs-only changes) with zero secrets—executing anti-cheat invariant checks, offline backend + `cardforge` pytest suites, and frontend Vitest + build checks.

When a PR needs a live benchmark run on Tier 1, GitHub Actions uses a strict **two-workflow split** (documented in detail in [docs/CI.md](docs/CI.md)):

1. **`eval-run.yml` (Untrusted PR Context):**
   - Triggered only when a maintainer applies the `run-eval` label (or via `workflow_dispatch`) and approves the `eval-live` environment gate.
   - Runs the PR code against public T1 images using `CI_GEMINI_API_KEY` within an enforced spend cap (`RB_EVAL_MAX_USD`).
   - Has **no access** to any ground-truth vault decryption secrets (`CI_AGE_IDENTITY` is absent).
   - Uploads predictions and cost ledger as the `sut-outputs` artifact.
2. **`eval-score.yml` (Trusted `main` Context):**
   - Triggered automatically via `workflow_run` after `eval-run.yml` completes.
   - Checks out **trusted code from `main` only**—untrusted PR code is never executed here.
   - Mounts `CI_AGE_IDENTITY`, validates `sut-outputs`, decrypts `evals/vault/t1.gt.enc`, runs `evals/score.py`, and posts an aggregate-only score comment on the PR (rate-limited, with no per-item ground-truth leaks).

> [!CAUTION]
> **Never use `pull_request_target` with PR code checkout.** Executing untrusted PR code in a workflow that holds repository write permissions or secrets (`CI_AGE_IDENTITY`, `CI_GEMINI_API_KEY`) would allow secret and ground-truth exfiltration. Keep PR execution and vault decryption strictly separated across `eval-run.yml` and `eval-score.yml`.
