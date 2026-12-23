"""FastAPI backend for Eval Curation Studio (spot-check reviewer + eval set builder).

Maintainer-only tooling under ``evals/``:
- Strictly enforces that ``feedback_dir`` (saved reviews & staged uploads) lives OUTSIDE ``repo_root``.
- Decrypts ``evals/vault/*.gt.enc`` in memory only; never writes plaintext GT to disk inside ``repo_root``.
- Reuses ``evals.intake_real.process_image`` & ``update_decks_json`` so new eval decks match ``rb-gt/1``.
"""

from __future__ import annotations

import datetime
import io
import json
import os
from pathlib import Path
import random
import re
import secrets
import shutil
from typing import Any, Dict, List, Literal, Optional

from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, field_validator

from evals import intake_real, vault
from evals.metrics.extraction import match_recipes_by_content, score_recipe
from evals.tiers import (
    ACTIVE_TIERS,
    corpus_dir_for,
    is_archived,
    is_known,
    normalize_tier,
    vault_candidates_for,
)

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _default_feedback_dir() -> Path:
    return Path("~/.cache/recipeboxer_curation").expanduser().resolve()


def _is_within(child: Path, parent: Path) -> bool:
    c = child.resolve()
    p = parent.resolve()
    try:
        c.relative_to(p)
        return True
    except ValueError:
        return False


def _validate_safe_segment(value: str, label: str = "identifier") -> str:
    raw = str(value or "").strip()
    if not raw or "/" in raw or "\\" in raw or "\0" in raw or raw in (".", "..") or ".." in raw:
        raise HTTPException(status_code=400, detail=f"Invalid {label}: {value!r}")
    return raw


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f".tmp.{os.getpid()}.{secrets.token_hex(4)}")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def _media_type_for(ext: str) -> str:
    e = ext.lower()
    if e in (".jpg", ".jpeg"):
        return "image/jpeg"
    if e == ".png":
        return "image/png"
    if e == ".webp":
        return "image/webp"
    if e in (".tif", ".tiff"):
        return "image/tiff"
    if e == ".bmp":
        return "image/bmp"
    return "application/octet-stream"


def _resolve_vault_file(tier: str, repo_root: Path, *, must_exist: bool = True) -> Path:
    t = normalize_tier(tier)
    if not is_known(t):
        raise HTTPException(status_code=400, detail=f"Unknown tier: {tier!r}")
    if is_archived(t):
        raise HTTPException(status_code=400, detail=f"Tier {t} is archived and read-only.")
    vault_dir = repo_root / "evals" / "vault"
    candidates = vault_candidates_for(t, vault_dir)
    for cand in candidates:
        if cand.exists():
            return cand
    if must_exist:
        raise HTTPException(status_code=404, detail=f"No encrypted vault found for tier {t}")
    return candidates[0]


def _load_gt_doc(vault_file: Path, identity_path: Optional[Path]) -> Dict[str, Any]:
    try:
        plaintext = vault.decrypt_bytes(vault_file.read_bytes(), identity_path=identity_path)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to decrypt vault {vault_file.name}: {exc}") from exc
    return json.loads(plaintext.decode("utf-8"))


def _save_gt_doc(vault_file: Path, gt_doc: Dict[str, Any], recipients_path: Optional[Path]) -> None:
    payload = json.dumps(gt_doc, indent=2).encode("utf-8")
    try:
        ciphertext = vault.encrypt_bytes(payload, recipients_path=recipients_path)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to re-encrypt vault {vault_file.name}: {exc}") from exc
    vault_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = vault_file.with_suffix(f".tmp.{secrets.token_hex(4)}")
    tmp_path.write_bytes(ciphertext)
    os.replace(tmp_path, vault_file)


def _deck_sample(
    recipes: List[Dict[str, Any]],
    *,
    sample_rate: float,
    seed: int,
) -> List[Dict[str, Any]]:
    eligible = [r for r in recipes if str(r.get("score_policy") or "").lower() != "exclude"]
    if not eligible:
        return []
    sample_size = max(1, min(len(eligible), int(round(len(eligible) * sample_rate))))
    rng = random.Random(seed)
    return rng.sample(eligible, sample_size)


# ---------------------------------------------------------------------------
# Pydantic request/response models
# ---------------------------------------------------------------------------
class FieldVerdicts(BaseModel):
    grouping: Literal["OK", "Wrong"] = "OK"
    title: Literal["OK", "Wrong"] = "OK"
    verbatim: Literal["OK", "Wrong"] = "OK"
    ingredients: Literal["OK", "Wrong"] = "OK"
    directions: Literal["OK", "Wrong"] = "OK"
    metadata: Literal["OK", "Wrong"] = "OK"


class SpotcheckReviewPayload(BaseModel):
    tier: str
    deck_id: str
    recipe_id: str
    field_verdicts: FieldVerdicts = Field(default_factory=FieldVerdicts)
    problem_tags: List[str] = Field(default_factory=list)
    overall: Literal["Approved", "Needs_Edits", "Exclude"] = "Approved"
    notes: str = ""


class ApplyStatusRequest(BaseModel):
    tier: str
    deck_id: str


class StructuredIngredientInput(BaseModel):
    raw: str = ""
    quantity: Optional[str] = None
    unit: Optional[str] = None
    item: str = ""
    section: Optional[str] = None
    note: Optional[str] = None


class StructuredPayload(BaseModel):
    model_config = {"populate_by_name": True}

    title: str = ""
    yield_str: Optional[str] = Field(default=None, alias="yield")
    source_note: Optional[str] = None
    ingredients: List[StructuredIngredientInput] = Field(default_factory=list)
    directions: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class UpdateStructuredRequest(BaseModel):
    tier: str
    deck_id: str
    recipe_id: str
    structured: StructuredPayload
    structured_status: Literal["verified", "drafted_unreviewed", "needs_edits", "pending_draft"] = "verified"


class OutputReviewPayload(BaseModel):
    run: str
    tier: str
    deck_id: str
    item_key: str
    verdict: Literal["Approved", "Needs_Work"] = "Approved"
    tags: List[str] = Field(default_factory=list)
    notes: str = ""


class CreateSessionRequest(BaseModel):
    tier: str = "T4"
    deck_id: str = "d01"
    deck_type: str = "real_user"


class ImportFolderRequest(BaseModel):
    folder_path: str


class BuilderImageRecord(BaseModel):
    staged_name: str
    original_name: str
    modality: str = "HANDWRITTEN"
    role: Literal["recipe", "distractor"] = "recipe"
    date_time_original: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None


VALID_START_REGIONS = frozenset({"", "top", "middle", "bottom", "left", "right"})


class BuilderRecipeGroup(BaseModel):
    recipe_id: str
    faces: List[str] = Field(default_factory=list)
    draft_hint: str = ""
    start_region: str = ""
    modality: str = "HANDWRITTEN"
    legibility: str = "good"
    era: str = "undated"
    pairing_inferred: bool = False
    famous: bool = False
    memorization_risk: bool = False
    score_policy: Literal["score", "exclude"] = "score"
    excluded_reason: Optional[str] = None

    @field_validator("start_region", mode="before")
    @classmethod
    def _normalize_start_region(cls, value: Any) -> str:
        if value is None:
            return ""
        cleaned = str(value).strip().lower()
        if cleaned not in VALID_START_REGIONS:
            valid_list = ", ".join(sorted(r for r in VALID_START_REGIONS if r))
            raise ValueError(f"Invalid start_region {value!r}; expected one of: {valid_list}, or empty.")
        return cleaned


class BuilderDraftPayload(BaseModel):
    session_id: str
    tier: str = "T4"
    deck_id: str = "d01"
    deck_type: str = "real_user"
    allow_shared_images: bool = True
    images: List[BuilderImageRecord] = Field(default_factory=list)
    recipes: List[BuilderRecipeGroup] = Field(default_factory=list)
    updated_at: Optional[str] = None
    committed_at: Optional[str] = None


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------
def create_app(
    repo_root: Optional[Path] = None,
    feedback_dir: Optional[Path] = None,
    identity_path: Optional[Path] = None,
    recipients_path: Optional[Path] = None,
) -> FastAPI:
    """Construct the Eval Curation Studio FastAPI application."""
    root = Path(repo_root).expanduser().resolve() if repo_root else _default_repo_root().resolve()
    fb_dir = Path(feedback_dir).expanduser().resolve() if feedback_dir else _default_feedback_dir()
    if _is_within(fb_dir, root):
        raise ValueError(
            f"feedback_dir ({fb_dir}) must live strictly OUTSIDE repository root ({root}) "
            "to keep reviews and staged images out of the codebase."
        )

    reviews_dir = fb_dir / "reviews"
    staging_dir = fb_dir / "staging"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="RecipeBoxer Eval Curation Studio", version="0.1.0")

    def _reviews_file(tier: str, deck_id: str) -> Path:
        t = _validate_safe_segment(normalize_tier(tier), "tier")
        d = _validate_safe_segment(deck_id, "deck_id")
        return reviews_dir / f"{t}_{d}_reviews.json"

    def _load_reviews(tier: str, deck_id: str) -> Dict[str, Any]:
        rf = _reviews_file(tier, deck_id)
        if rf.exists():
            try:
                data = json.loads(rf.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {"tier": normalize_tier(tier), "deck_id": deck_id, "reviews": {}}

    def _review_counts(recipes: List[Dict[str, Any]], sample_ids: set, reviews_map: Dict[str, Any]) -> Dict[str, int]:
        approved = sum(1 for v in reviews_map.values() if v.get("overall") == "Approved")
        needs_edits = sum(1 for v in reviews_map.values() if v.get("overall") == "Needs_Edits")
        excluded = sum(1 for v in reviews_map.values() if v.get("overall") == "Exclude")
        reviewed_in_sample = sum(1 for rid in sample_ids if rid in reviews_map)
        return {
            "total": len(recipes),
            "sampled": len(sample_ids),
            "reviewed_total": len(reviews_map),
            "reviewed_in_sample": reviewed_in_sample,
            "approved": approved,
            "needs_edits": needs_edits,
            "excluded": excluded,
        }

    def _draft_path(session_id: str) -> Path:
        sid = _validate_safe_segment(session_id, "session_id")
        return staging_dir / sid / "draft.json"

    def _load_draft(session_id: str) -> BuilderDraftPayload:
        dp = _draft_path(session_id)
        if not dp.exists():
            raise HTTPException(status_code=404, detail=f"Builder session {session_id!r} not found")
        return BuilderDraftPayload.model_validate(json.loads(dp.read_text(encoding="utf-8")))

    def _save_draft(draft: BuilderDraftPayload) -> BuilderDraftPayload:
        draft.tier = normalize_tier(draft.tier)
        draft.updated_at = _utc_now_iso()
        dp = _draft_path(draft.session_id)
        _atomic_write_json(dp, draft.model_dump())
        return draft

    # -----------------------------------------------------------------------
    # Spot-Check Reviewer Routes
    # -----------------------------------------------------------------------
    @app.get("/api/spotcheck/tiers")
    def list_spotcheck_tiers() -> Dict[str, Any]:
        tiers_out: List[Dict[str, Any]] = []
        vault_dir = root / "evals" / "vault"
        for t in ACTIVE_TIERS:
            if t == "T0":
                continue
            v_file = next((c for c in vault_candidates_for(t, vault_dir) if c.exists()), None)
            if v_file is None:
                continue
            doc = _load_gt_doc(v_file, identity_path)
            decks_summary = []
            for d in doc.get("decks", []):
                recs = d.get("recipes", [])
                decks_summary.append({
                    "deck_id": d.get("deck_id", "d01"),
                    "n_images": len(d.get("images", [])),
                    "n_recipes": len(recs),
                })
            tiers_out.append({
                "tier": t,
                "vault_file": v_file.name,
                "decks": decks_summary,
            })
        return {"tiers": tiers_out, "feedback_dir": str(fb_dir)}

    @app.get("/api/spotcheck/recipes")
    def get_spotcheck_recipes(
        tier: str = Query(default="T3"),
        deck_id: str = Query(default="d01"),
        mode: Literal["sample", "all", "unreviewed", "needs_edits"] = Query(default="sample"),
        sample_rate: float = Query(default=0.2, ge=0.01, le=1.0),
        seed: int = Query(default=42),
    ) -> Dict[str, Any]:
        v_file = _resolve_vault_file(tier, root, must_exist=True)
        doc = _load_gt_doc(v_file, identity_path)
        t_norm = normalize_tier(tier)
        deck = next((d for d in doc.get("decks", []) if d.get("deck_id") == deck_id), None)
        if deck is None:
            raise HTTPException(status_code=404, detail=f"Deck {deck_id!r} not found in tier {t_norm}")

        recipes: List[Dict[str, Any]] = deck.get("recipes", [])
        sample_list = _deck_sample(recipes, sample_rate=sample_rate, seed=seed)
        sample_ids = {r.get("recipe_id") for r in sample_list}

        rev_doc = _load_reviews(t_norm, deck_id)
        reviews_map: Dict[str, Any] = rev_doc.get("reviews", {})

        if mode == "sample":
            selected = sample_list
        elif mode == "unreviewed":
            selected = [r for r in recipes if r.get("recipe_id") not in reviews_map]
        elif mode == "needs_edits":
            selected = [
                r for r in recipes
                if (reviews_map.get(r.get("recipe_id"), {}) or {}).get("overall") in ("Needs_Edits", "Exclude")
            ]
        else:
            selected = recipes

        items = []
        for r in selected:
            rid = r.get("recipe_id")
            items.append({
                "recipe_id": rid,
                "faces": r.get("faces", []),
                "verbatim": r.get("verbatim", []),
                "structured": r.get("structured") or {},
                "structured_status": r.get("structured_status", "pending_draft"),
                "difficulty": r.get("difficulty") or {},
                "modality": r.get("modality"),
                "era": r.get("era"),
                "pairing_inferred": bool(r.get("pairing_inferred", False)),
                "famous": bool(r.get("famous", False)),
                "memorization_risk": bool(r.get("memorization_risk", False)),
                "memorization_score": r.get("memorization_score"),
                "score_policy": r.get("score_policy", "score"),
                "excluded_reason": r.get("excluded_reason"),
                "draft_hint": r.get("draft_hint"),
                "start_region": r.get("start_region"),
                "in_default_sample": rid in sample_ids,
                "review": reviews_map.get(rid),
            })

        return {
            "tier": t_norm,
            "deck_id": deck_id,
            "mode": mode,
            "seed": seed,
            "sample_rate": sample_rate,
            "counts": _review_counts(recipes, sample_ids, reviews_map),
            "items": items,
        }

    @app.get("/api/spotcheck/image/{tier}/{deck_id}/{image_id}")
    def get_spotcheck_image(tier: str, deck_id: str, image_id: str) -> Response:
        t_norm = normalize_tier(tier)
        if not is_known(t_norm) or is_archived(t_norm):
            raise HTTPException(status_code=400, detail=f"Invalid or archived tier {tier!r}")
        d_seg = _validate_safe_segment(deck_id, "deck_id")
        img_seg = _validate_safe_segment(image_id, "image_id")
        ext = Path(img_seg).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported image extension: {ext}")

        c_dir = (corpus_dir_for(t_norm, root) / d_seg).resolve()
        img_path = (c_dir / img_seg).resolve()
        if not _is_within(img_path, c_dir) or not img_path.is_file():
            raise HTTPException(status_code=404, detail="Image not found")

        return FileResponse(
            img_path,
            media_type=_media_type_for(ext),
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @app.post("/api/spotcheck/review")
    def save_spotcheck_review(payload: SpotcheckReviewPayload) -> Dict[str, Any]:
        t_norm = normalize_tier(payload.tier)
        v_file = _resolve_vault_file(t_norm, root, must_exist=True)
        doc = _load_gt_doc(v_file, identity_path)
        deck = next((d for d in doc.get("decks", []) if d.get("deck_id") == payload.deck_id), None)
        if deck is None:
            raise HTTPException(status_code=404, detail=f"Deck {payload.deck_id!r} not found")
        recipes = deck.get("recipes", [])
        if not any(r.get("recipe_id") == payload.recipe_id for r in recipes):
            raise HTTPException(status_code=404, detail=f"Recipe {payload.recipe_id!r} not found")

        rev_doc = _load_reviews(t_norm, payload.deck_id)
        review_record = {
            "recipe_id": payload.recipe_id,
            "field_verdicts": payload.field_verdicts.model_dump(),
            "problem_tags": [t.strip() for t in payload.problem_tags if t and t.strip()],
            "overall": payload.overall,
            "notes": payload.notes.strip(),
            "reviewed_at": _utc_now_iso(),
        }
        rev_doc.setdefault("reviews", {})[payload.recipe_id] = review_record
        rev_doc["updated_at"] = _utc_now_iso()
        _atomic_write_json(_reviews_file(t_norm, payload.deck_id), rev_doc)

        sample_ids = {r.get("recipe_id") for r in _deck_sample(recipes, sample_rate=0.2, seed=42)}
        return {
            "saved": True,
            "review": review_record,
            "counts": _review_counts(recipes, sample_ids, rev_doc["reviews"]),
        }

    @app.get("/api/spotcheck/export")
    def export_spotcheck_feedback(
        tier: str = Query(default="T3"),
        deck_id: str = Query(default="d01"),
        format: Literal["markdown", "json"] = Query(default="markdown"),
    ) -> Response:
        t_norm = normalize_tier(tier)
        rev_doc = _load_reviews(t_norm, deck_id)
        reviews_map: Dict[str, Any] = rev_doc.get("reviews", {})
        if format == "json":
            return JSONResponse(rev_doc)

        approved = [r for r in reviews_map.values() if r.get("overall") == "Approved"]
        needs_edits = [r for r in reviews_map.values() if r.get("overall") == "Needs_Edits"]
        excluded = [r for r in reviews_map.values() if r.get("overall") == "Exclude"]

        def _append_review_entry(rec: Dict[str, Any]) -> None:
            verdicts = rec.get("field_verdicts") or {}
            wrong_fields = [k for k, v in verdicts.items() if v != "OK"]
            tags = rec.get("problem_tags") or []
            notes = (rec.get("notes") or "").strip()
            lines.append(f"### `{rec.get('recipe_id')}` — **{rec.get('overall')}**")
            if wrong_fields:
                lines.append(f"- **Wrong fields:** {', '.join(wrong_fields)}")
            if tags:
                lines.append(f"- **Problem tags:** {', '.join(tags)}")
            if notes:
                lines.append(f"- **Notes:** {notes}")
            lines.append("")

        approved_with_notes = [
            rec
            for rec in approved
            if (rec.get("notes") or "").strip()
            or (rec.get("problem_tags") or [])
            or any(v != "OK" for v in (rec.get("field_verdicts") or {}).values())
        ]

        lines = [
            f"# Spot-Check Feedback — Tier {t_norm} / Deck `{deck_id}`",
            "",
            f"- **Reviewed:** {len(reviews_map)} recipe(s)",
            f"- **Approved:** {len(approved)}",
            f"- **Needs Edits:** {len(needs_edits)}",
            f"- **Excluded:** {len(excluded)}",
            "",
        ]
        if needs_edits or excluded:
            lines.append("## Flagged / Problem Recipes")
            lines.append("")
            for rec in sorted(needs_edits + excluded, key=lambda x: x.get("recipe_id", "")):
                _append_review_entry(rec)
        elif approved_with_notes:
            lines.append("All reviewed recipes were marked **Approved** (see notes below).")
            lines.append("")
        else:
            lines.append("All reviewed recipes were marked **Approved** with no issues flagged.")

        if approved_with_notes:
            lines.append("## Approved Recipes with Notes / Tags")
            lines.append("")
            for rec in sorted(approved_with_notes, key=lambda x: x.get("recipe_id", "")):
                _append_review_entry(rec)

        return PlainTextResponse("\n".join(lines), media_type="text/markdown; charset=utf-8")

    @app.post("/api/spotcheck/apply-status")
    def apply_spotcheck_status(req: ApplyStatusRequest) -> Dict[str, Any]:
        t_norm = normalize_tier(req.tier)
        v_file = _resolve_vault_file(t_norm, root, must_exist=True)
        doc = _load_gt_doc(v_file, identity_path)
        deck = next((d for d in doc.get("decks", []) if d.get("deck_id") == req.deck_id), None)
        if deck is None:
            raise HTTPException(status_code=404, detail=f"Deck {req.deck_id!r} not found")

        rev_doc = _load_reviews(t_norm, req.deck_id)
        reviews_map: Dict[str, Any] = rev_doc.get("reviews", {})
        if not reviews_map:
            return {"updated": 0, "approved": 0, "needs_edits": 0, "excluded": 0, "vault_file": v_file.name}

        n_upd = n_app = n_edit = n_exc = 0
        for rec in deck.get("recipes", []):
            rid = rec.get("recipe_id")
            if rid not in reviews_map:
                continue
            rev = reviews_map[rid]
            overall = rev.get("overall")
            if overall == "Approved":
                rec["structured_status"] = "verified"
                n_app += 1
                n_upd += 1
            elif overall == "Needs_Edits":
                rec["structured_status"] = "needs_edits"
                n_edit += 1
                n_upd += 1
            elif overall == "Exclude":
                rec["score_policy"] = "exclude"
                rec["excluded_reason"] = rec.get("excluded_reason") or "human_spotcheck_exclude"
                n_exc += 1
                n_upd += 1
            rec["spotcheck_review"] = {
                "overall": overall,
                "field_verdicts": rev.get("field_verdicts", {}),
                "problem_tags": rev.get("problem_tags", []),
                "notes": rev.get("notes", ""),
                "reviewed_at": rev.get("reviewed_at"),
            }

        doc["updated"] = _utc_now_iso()
        _save_gt_doc(v_file, doc, recipients_path)
        return {
            "updated": n_upd,
            "approved": n_app,
            "needs_edits": n_edit,
            "excluded": n_exc,
            "vault_file": v_file.name,
        }

    @app.post("/api/spotcheck/update-structured")
    def update_spotcheck_structured(req: UpdateStructuredRequest) -> Dict[str, Any]:
        t_norm = normalize_tier(req.tier)
        v_file = _resolve_vault_file(t_norm, root, must_exist=True)
        doc = _load_gt_doc(v_file, identity_path)
        deck = next((d for d in doc.get("decks", []) if d.get("deck_id") == req.deck_id), None)
        if deck is None:
            raise HTTPException(status_code=404, detail=f"Deck {req.deck_id!r} not found")

        rec = next((r for r in deck.get("recipes", []) if r.get("recipe_id") == req.recipe_id), None)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Recipe {req.recipe_id!r} not found")

        ing_rows: List[Dict[str, Any]] = []
        for ing in req.structured.ingredients:
            raw_clean = ing.raw.strip()
            item_clean = ing.item.strip()
            if not raw_clean and not item_clean:
                continue
            row: Dict[str, Any] = {
                "raw": raw_clean or item_clean,
                "quantity": (ing.quantity.strip() or None) if ing.quantity is not None else None,
                "unit": (ing.unit.strip() or None) if ing.unit is not None else None,
                "item": item_clean or raw_clean,
                "section": (ing.section.strip() or None) if ing.section is not None else None,
            }
            if ing.note and ing.note.strip():
                row["note"] = ing.note.strip()
            ing_rows.append(row)

        structured_dict = {
            "title": req.structured.title.strip(),
            "yield": (req.structured.yield_str.strip() or None) if req.structured.yield_str is not None else None,
            "source_note": (req.structured.source_note.strip() or None) if req.structured.source_note is not None else None,
            "ingredients": ing_rows,
            "directions": [s.strip() for s in req.structured.directions if s and s.strip()],
            "notes": [n.strip() for n in req.structured.notes if n and n.strip()],
        }
        rec["structured"] = structured_dict
        rec["structured_status"] = req.structured_status
        doc["updated"] = _utc_now_iso()
        _save_gt_doc(v_file, doc, recipients_path)

        return {
            "saved": True,
            "tier": t_norm,
            "deck_id": req.deck_id,
            "recipe_id": req.recipe_id,
            "structured_status": req.structured_status,
            "structured": structured_dict,
            "vault_file": v_file.name,
        }

    # -----------------------------------------------------------------------
    # Final Output Review Routes (evals/reports/*/outputs.json vs GT)
    # -----------------------------------------------------------------------
    def _output_reviews_file(run_name: str, tier: str, deck_id: str) -> Path:
        r_seg = _validate_safe_segment(run_name, "run")
        t_seg = _validate_safe_segment(normalize_tier(tier), "tier")
        d_seg = _validate_safe_segment(deck_id, "deck_id")
        return reviews_dir / f"output__{r_seg}__{t_seg}__{d_seg}_reviews.json"

    def _load_output_reviews(run_name: str, tier: str, deck_id: str) -> Dict[str, Any]:
        rf = _output_reviews_file(run_name, tier, deck_id)
        if rf.exists():
            try:
                data = json.loads(rf.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {"run": run_name, "tier": normalize_tier(tier), "deck_id": deck_id, "reviews": {}}

    @app.get("/api/outputs/runs")
    def list_output_runs() -> Dict[str, Any]:
        reports_dir = (root / "evals" / "reports").resolve()
        runs: List[Dict[str, Any]] = []
        if reports_dir.is_dir():
            candidates = sorted(
                [p for p in reports_dir.iterdir() if p.is_dir() and (p / "outputs.json").is_file()],
                key=lambda x: x.stat().st_mtime,
                reverse=True,
            )
            for run_dir in candidates:
                try:
                    data = json.loads((run_dir / "outputs.json").read_text(encoding="utf-8"))
                except Exception:
                    continue
                t_raw = data.get("tier") or "T3"
                t_norm = normalize_tier(t_raw) if is_known(normalize_tier(t_raw)) else str(t_raw)
                decks_meta = []
                for d in data.get("decks", []):
                    decks_meta.append({
                        "deck_id": d.get("deck_id", "d01"),
                        "n_recipes": len(d.get("recipes", [])),
                        "status": d.get("status", "ok"),
                    })
                report_dirs = [
                    sub.name
                    for sub in sorted(run_dir.iterdir())
                    if sub.is_dir() and (sub / "report.json").is_file()
                ]
                runs.append({
                    "run": run_dir.name,
                    "run_id": data.get("run_id"),
                    "tier": t_norm,
                    "decks": decks_meta,
                    "report_dirs": report_dirs,
                })
        return {"runs": runs}

    @app.get("/api/outputs/compare")
    def compare_output_run(
        run: str = Query(...),
        deck_id: Optional[str] = Query(default=None),
        filter_mode: Literal["all", "matched", "low_score", "unmatched", "omitted", "excluded"] = Query(default="all"),
    ) -> Dict[str, Any]:
        run_seg = _validate_safe_segment(run, "run")
        reports_dir = (root / "evals" / "reports").resolve()
        run_dir = (reports_dir / run_seg).resolve()
        outputs_file = run_dir / "outputs.json"
        if not _is_within(run_dir, reports_dir) or not outputs_file.is_file():
            raise HTTPException(status_code=404, detail=f"Run outputs not found: {run!r}")

        out_data = json.loads(outputs_file.read_text(encoding="utf-8"))
        t_norm = normalize_tier(out_data.get("tier") or "T3")
        if not is_known(t_norm) or is_archived(t_norm):
            raise HTTPException(status_code=400, detail=f"Unsupported run tier: {t_norm!r}")

        decks = out_data.get("decks", [])
        if not decks:
            raise HTTPException(status_code=404, detail=f"No decks recorded in run {run_seg!r}")
        sel_deck_id = deck_id or decks[0].get("deck_id", "d01")
        out_deck = next((d for d in decks if d.get("deck_id") == sel_deck_id), None)
        if out_deck is None:
            raise HTTPException(status_code=404, detail=f"Deck {sel_deck_id!r} not found in run {run_seg!r}")

        pred_raw_list: List[Dict[str, Any]] = out_deck.get("recipes", [])

        # Normalize Recipe Schema v2 dict -> scoring dict identically to evaluator.py
        from recipeboxer.models.recipe import Recipe as _RecipeModel

        pred_for_match: List[Dict[str, Any]] = []
        for pr in pred_raw_list:
            rec_obj = pr.get("recipe")
            scoring_rec = None
            if isinstance(rec_obj, dict) and "sections" in rec_obj:
                try:
                    scoring_rec = _RecipeModel.model_validate(rec_obj).to_scoring_dict()
                except Exception:
                    scoring_rec = None
            elif isinstance(rec_obj, dict):
                scoring_rec = rec_obj
            pred_for_match.append({"image_ids": pr.get("image_ids", []), "recipe": scoring_rec})

        # Load matching vault GT (if present)
        gold_all: List[Dict[str, Any]] = []
        gold_text: List[Dict[str, Any]] = []
        has_gt = False
        try:
            v_file = _resolve_vault_file(t_norm, root, must_exist=True)
            gt_doc = _load_gt_doc(v_file, identity_path)
            gt_deck = next((d for d in gt_doc.get("decks", []) if d.get("deck_id") == sel_deck_id), None)
            if gt_deck is not None:
                has_gt = True
                gold_all = gt_deck.get("recipes", [])
                gold_text = [
                    r for r in gold_all
                    if str(r.get("score_policy") or "score").lower() != "exclude"
                    and not r.get("excluded_reason")
                    and (r.get("verbatim") or (isinstance(r.get("structured"), dict) and len(r["structured"]) > 0))
                ]
        except HTTPException:
            pass

        rev_doc = _load_output_reviews(run_seg, t_norm, sel_deck_id)
        reviews_map: Dict[str, Any] = rev_doc.get("reviews", {})

        def _norm_face(fid: Any) -> str:
            return str(fid or "").strip().replace("\\", "/").rsplit("/", 1)[-1]

        items: List[Dict[str, Any]] = []
        if has_gt and gold_text:
            scored_all = [
                r for r in gold_all
                if str(r.get("score_policy") or "score").lower() != "exclude" and not r.get("excluded_reason")
            ]
            excluded_all = [
                r for r in gold_all
                if str(r.get("score_policy") or "score").lower() == "exclude" or bool(r.get("excluded_reason"))
            ]
            scored_faces = {_norm_face(f) for r in scored_all for f in (r.get("faces") or []) if str(f or "").strip()}
            excluded_faces_only = {
                _norm_face(f) for r in excluded_all for f in (r.get("faces") or []) if str(f or "").strip()
            } - scored_faces

            active_raw_list: List[Dict[str, Any]] = []
            active_match_list: List[Dict[str, Any]] = []
            excluded_pred_pairs: List[Tuple[int, Dict[str, Any], Optional[Dict[str, Any]]]] = []
            for orig_idx, (pr_raw, pr_match) in enumerate(zip(pred_raw_list, pred_for_match)):
                p_faces = {_norm_face(f) for f in (pr_raw.get("image_ids") or pr_raw.get("faces") or []) if str(f or "").strip()}
                if p_faces and p_faces.issubset(excluded_faces_only):
                    excluded_pred_pairs.append((orig_idx, pr_raw, None))
                else:
                    active_raw_list.append(pr_raw)
                    active_match_list.append(pr_match)

            matched_pairs, unmatched_preds, unmatched_golds = match_recipes_by_content(
                active_match_list, gold_text, min_overlap=0.10
            )
            if excluded_all and unmatched_preds:
                unmatched_match_objs = [active_match_list[p_idx] for p_idx in unmatched_preds]
                excl_matches, _, _ = match_recipes_by_content(
                    unmatched_match_objs,
                    excluded_all,
                    min_overlap=0.10,
                    require_face_overlap=True,
                )
                matched_excl_p: set = set()
                for local_p_idx, eg_idx, _sim in excl_matches:
                    p_idx = unmatched_preds[local_p_idx]
                    matched_excl_p.add(p_idx)
                    excluded_pred_pairs.append((p_idx, active_raw_list[p_idx], excluded_all[eg_idx]))
                if matched_excl_p:
                    unmatched_preds = [p_idx for p_idx in unmatched_preds if p_idx not in matched_excl_p]
            for p_idx, g_idx, sim in matched_pairs:
                pr_raw = active_raw_list[p_idx]
                pr_match = active_match_list[p_idx]
                g_rec = gold_text[g_idx]
                g_struct = g_rec.get("structured")
                g_status = g_rec.get("structured_status", "pending_draft")
                target_g_struct = (
                    g_struct
                    if (isinstance(g_struct, dict) and g_struct and g_status not in ("pending", "pending_text_only_draft", "pending_draft"))
                    else None
                )
                row = score_recipe(
                    pred=pr_match.get("recipe"),
                    gold_structured=target_g_struct,
                    gold_verbatim=g_rec.get("verbatim"),
                )
                ing_f1 = row.get("ingredient_f1")
                ece_ok = bool((sim >= 0.5) and (ing_f1 is not None and ing_f1 >= 0.7))
                pred_id = pr_raw.get("pred_id") or f"p{p_idx}"
                gold_id = g_rec.get("recipe_id") or f"g{g_idx}"
                item_key = f"matched:{gold_id}:{pred_id}"
                pf_set = {_norm_face(f) for f in (pr_raw.get("image_ids") or []) if str(f or "").strip()}
                gf_set = {_norm_face(f) for f in (g_rec.get("faces") or []) if str(f or "").strip()}
                items.append({
                    "item_key": item_key,
                    "match_status": "matched",
                    "face_mismatch": bool(pf_set and gf_set and pf_set != gf_set),
                    "content_similarity": round(float(sim), 4),
                    "ece_correct": ece_ok,
                    "metrics": {
                        "title_cer": row.get("title_cer"),
                        "ingredient_f1": ing_f1,
                        "qty_unit_match": row.get("qty_unit_exact"),
                        "direction_f1": row.get("direction_f1"),
                        "hallucination_rate": row.get("hallucination_rate"),
                        "omission_rate": row.get("omission_rate"),
                        "verbatim_cer": row.get("verbatim_cer"),
                    },
                    "pred": pr_raw,
                    "gold": {
                        "recipe_id": gold_id,
                        "faces": g_rec.get("faces", []),
                        "verbatim": g_rec.get("verbatim", []),
                        "structured": g_struct or {},
                        "structured_status": g_status,
                    },
                    "review": reviews_map.get(item_key),
                })

            for p_idx in unmatched_preds:
                pr_raw = active_raw_list[p_idx]
                pred_id = pr_raw.get("pred_id") or f"p{p_idx}"
                item_key = f"pred:{p_idx}:{pred_id}"
                items.append({
                    "item_key": item_key,
                    "match_status": "unmatched_pred",
                    "face_mismatch": False,
                    "content_similarity": 0.0,
                    "ece_correct": False,
                    "metrics": {},
                    "pred": pr_raw,
                    "gold": None,
                    "review": reviews_map.get(item_key),
                })

            for g_idx in unmatched_golds:
                g_rec = gold_text[g_idx]
                gold_id = g_rec.get("recipe_id") or f"g{g_idx}"
                item_key = f"gold:{gold_id}"
                items.append({
                    "item_key": item_key,
                    "match_status": "omitted_gold",
                    "face_mismatch": False,
                    "content_similarity": 0.0,
                    "ece_correct": False,
                    "metrics": {},
                    "pred": None,
                    "gold": {
                        "recipe_id": gold_id,
                        "faces": g_rec.get("faces", []),
                        "verbatim": g_rec.get("verbatim", []),
                        "structured": g_rec.get("structured") or {},
                        "structured_status": g_rec.get("structured_status", "pending_draft"),
                    },
                    "review": reviews_map.get(item_key),
                })

            for orig_idx, pr_raw, pre_matched_excl in excluded_pred_pairs:
                pred_id = pr_raw.get("pred_id") or f"p{orig_idx}"
                pf_set = {_norm_face(f) for f in (pr_raw.get("image_ids") or []) if str(f or "").strip()}
                matched_excl = pre_matched_excl or next(
                    (
                        r for r in excluded_all
                        if pf_set & {_norm_face(f) for f in (r.get("faces") or [])}
                    ),
                    None,
                )
                gold_id = (matched_excl or {}).get("recipe_id") or "excluded"
                item_key = f"excluded:{gold_id}:{pred_id}"
                items.append({
                    "item_key": item_key,
                    "match_status": "excluded_gold",
                    "face_mismatch": False,
                    "content_similarity": None,
                    "ece_correct": None,
                    "metrics": {},
                    "pred": pr_raw,
                    "gold": {
                        "recipe_id": gold_id,
                        "faces": (matched_excl or {}).get("faces", []),
                        "verbatim": (matched_excl or {}).get("verbatim", []),
                        "structured": (matched_excl or {}).get("structured") or {},
                        "structured_status": (matched_excl or {}).get("structured_status", "excluded"),
                        "excluded_reason": (matched_excl or {}).get("excluded_reason"),
                    } if matched_excl else None,
                    "review": reviews_map.get(item_key),
                })
        else:
            for p_idx, pr_raw in enumerate(pred_raw_list):
                pred_id = pr_raw.get("pred_id") or f"p{p_idx}"
                item_key = f"pred:{p_idx}:{pred_id}"
                items.append({
                    "item_key": item_key,
                    "match_status": "pred_only",
                    "face_mismatch": False,
                    "content_similarity": None,
                    "ece_correct": None,
                    "metrics": {},
                    "pred": pr_raw,
                    "gold": None,
                    "review": reviews_map.get(item_key),
                })

        counts = {
            "total": len(items),
            "matched": sum(1 for i in items if i["match_status"] == "matched"),
            "low_score": sum(
                1 for i in items
                if i["match_status"] == "matched"
                and i["metrics"].get("ingredient_f1") is not None
                and i["metrics"]["ingredient_f1"] < 0.7
            ),
            "unmatched": sum(1 for i in items if i["match_status"] == "unmatched_pred"),
            "omitted": sum(1 for i in items if i["match_status"] == "omitted_gold"),
            "excluded": sum(1 for i in items if i["match_status"] == "excluded_gold"),
            "reviewed": len(reviews_map),
        }

        if filter_mode == "matched":
            filtered = [i for i in items if i["match_status"] == "matched"]
        elif filter_mode == "low_score":
            filtered = [
                i for i in items
                if i["match_status"] == "matched"
                and i["metrics"].get("ingredient_f1") is not None
                and i["metrics"]["ingredient_f1"] < 0.7
            ]
        elif filter_mode == "unmatched":
            filtered = [i for i in items if i["match_status"] == "unmatched_pred"]
        elif filter_mode == "omitted":
            filtered = [i for i in items if i["match_status"] == "omitted_gold"]
        elif filter_mode == "excluded":
            filtered = [i for i in items if i["match_status"] == "excluded_gold"]
        else:
            filtered = items

        return {
            "run": run_seg,
            "tier": t_norm,
            "deck_id": sel_deck_id,
            "has_gt": has_gt,
            "counts": counts,
            "items": filtered,
        }

    @app.post("/api/outputs/review")
    def save_output_review(payload: OutputReviewPayload) -> Dict[str, Any]:
        run_seg = _validate_safe_segment(payload.run, "run")
        t_norm = normalize_tier(payload.tier)
        rev_doc = _load_output_reviews(run_seg, t_norm, payload.deck_id)
        rec = {
            "item_key": payload.item_key,
            "verdict": payload.verdict,
            "tags": [t.strip() for t in payload.tags if t and t.strip()],
            "notes": payload.notes.strip(),
            "reviewed_at": _utc_now_iso(),
        }
        rev_doc.setdefault("reviews", {})[payload.item_key] = rec
        rev_doc["updated_at"] = _utc_now_iso()
        _atomic_write_json(_output_reviews_file(run_seg, t_norm, payload.deck_id), rev_doc)
        return {"saved": True, "review": rec, "reviewed_count": len(rev_doc["reviews"])}

    @app.get("/api/outputs/export")
    def export_output_reviews(
        run: str = Query(...),
        tier: str = Query(default="T3"),
        deck_id: str = Query(default="d01"),
    ) -> Response:
        run_seg = _validate_safe_segment(run, "run")
        t_norm = normalize_tier(tier)
        rev_doc = _load_output_reviews(run_seg, t_norm, deck_id)
        reviews_map: Dict[str, Any] = rev_doc.get("reviews", {})
        flagged = [r for r in reviews_map.values() if r.get("verdict") == "Needs_Work" or r.get("notes") or r.get("tags")]
        lines = [
            f"# Final Output Review — Run `{run_seg}` ({t_norm} / `{deck_id}`)",
            "",
            f"- **Reviewed:** {len(reviews_map)} item(s)",
            f"- **Flagged / With Notes:** {len(flagged)}",
            "",
        ]
        for rec in sorted(flagged, key=lambda x: x.get("item_key", "")):
            lines.append(f"### `{rec.get('item_key')}` — **{rec.get('verdict')}**")
            if rec.get("tags"):
                lines.append(f"- **Tags:** {', '.join(rec['tags'])}")
            if rec.get("notes"):
                lines.append(f"- **Notes:** {rec['notes']}")
            lines.append("")
        return PlainTextResponse("\n".join(lines), media_type="text/markdown; charset=utf-8")

    # -----------------------------------------------------------------------
    # Eval Set Builder Routes
    # -----------------------------------------------------------------------
    @app.get("/api/builder/sessions")
    def list_builder_sessions() -> Dict[str, Any]:
        sessions: List[Dict[str, Any]] = []
        for p in sorted(staging_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            dp = p / "draft.json"
            if p.is_dir() and dp.exists():
                try:
                    d = json.loads(dp.read_text(encoding="utf-8"))
                    sessions.append({
                        "session_id": d.get("session_id", p.name),
                        "tier": d.get("tier", "T4"),
                        "deck_id": d.get("deck_id", "d01"),
                        "deck_type": d.get("deck_type", "real_user"),
                        "n_images": len(d.get("images", [])),
                        "n_recipes": len(d.get("recipes", [])),
                        "updated_at": d.get("updated_at"),
                        "committed_at": d.get("committed_at"),
                    })
                except Exception:
                    continue
        return {"sessions": sessions}

    @app.post("/api/builder/sessions")
    def create_builder_session(req: CreateSessionRequest) -> Dict[str, Any]:
        t_norm = normalize_tier(req.tier)
        if not is_known(t_norm) or is_archived(t_norm) or t_norm == "T0":
            raise HTTPException(status_code=400, detail=f"Target tier must be an active non-T0 tier, got {req.tier!r}")
        if not _ID_RE.match(req.deck_id):
            raise HTTPException(status_code=400, detail=f"Invalid deck_id {req.deck_id!r}")

        sid = f"evalset_{secrets.token_hex(4)}"
        s_dir = staging_dir / sid
        (s_dir / "images").mkdir(parents=True, exist_ok=True)
        draft = BuilderDraftPayload(
            session_id=sid,
            tier=t_norm,
            deck_id=req.deck_id,
            deck_type=req.deck_type,
            updated_at=_utc_now_iso(),
        )
        _save_draft(draft)
        return draft.model_dump()

    @app.get("/api/builder/sessions/{session_id}")
    def get_builder_session(session_id: str) -> Dict[str, Any]:
        return _load_draft(session_id).model_dump()

    @app.put("/api/builder/sessions/{session_id}")
    def update_builder_session(session_id: str, payload: BuilderDraftPayload) -> Dict[str, Any]:
        _load_draft(session_id)
        t_norm = normalize_tier(payload.tier)
        if not is_known(t_norm) or is_archived(t_norm) or t_norm == "T0":
            raise HTTPException(status_code=400, detail=f"Target tier {payload.tier!r} is invalid or read-only")
        if not _ID_RE.match(payload.deck_id):
            raise HTTPException(status_code=400, detail=f"Invalid deck_id {payload.deck_id!r}")
        payload.session_id = _validate_safe_segment(session_id, "session_id")
        return _save_draft(payload).model_dump()

    def _stage_image_file(src_bytes: bytes, orig_name: str, images_dir: Path) -> BuilderImageRecord:
        ext = Path(orig_name).suffix.lower() or ".jpg"
        if ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported image extension: {orig_name!r}")
        staged_name = f"src_{secrets.token_hex(6)}{ext}"
        dest = images_dir / staged_name
        dest.write_bytes(src_bytes)

        dto: Optional[str] = None
        width: Optional[int] = None
        height: Optional[int] = None
        try:
            with Image.open(dest) as im:
                dto = intake_real.extract_date_time_original(im)
                oriented = ImageOps.exif_transpose(im)
                width, height = oriented.size
        except Exception as exc:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"Unreadable image {orig_name!r}: {exc}") from exc

        return BuilderImageRecord(
            staged_name=staged_name,
            original_name=Path(orig_name).name,
            date_time_original=dto,
            width=width,
            height=height,
        )

    @app.post("/api/builder/sessions/{session_id}/upload")
    async def upload_builder_images(
        session_id: str,
        files: List[UploadFile] = File(...),
    ) -> Dict[str, Any]:
        draft = _load_draft(session_id)
        images_dir = staging_dir / draft.session_id / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        added: List[BuilderImageRecord] = []
        for f in files:
            content = await f.read()
            rec = _stage_image_file(content, f.filename or "upload.jpg", images_dir)
            draft.images.append(rec)
            added.append(rec)
        _save_draft(draft)
        return {"added": [a.model_dump() for a in added], "draft": draft.model_dump()}

    @app.post("/api/builder/sessions/{session_id}/import-folder")
    def import_folder_images(session_id: str, req: ImportFolderRequest) -> Dict[str, Any]:
        draft = _load_draft(session_id)
        folder = Path(req.folder_path).expanduser().resolve()
        if not folder.is_dir():
            raise HTTPException(status_code=400, detail=f"Folder not found: {req.folder_path!r}")
        images_dir = staging_dir / draft.session_id / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        added: List[BuilderImageRecord] = []
        candidates = sorted(
            [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS],
            key=lambda p: p.name.lower(),
        )
        if not candidates:
            raise HTTPException(status_code=400, detail=f"No supported images found in {folder}")
        for src in candidates:
            rec = _stage_image_file(src.read_bytes(), src.name, images_dir)
            draft.images.append(rec)
            added.append(rec)
        _save_draft(draft)
        return {"added": [a.model_dump() for a in added], "draft": draft.model_dump()}

    @app.get("/api/builder/sessions/{session_id}/image/{staged_name}")
    def get_builder_image(session_id: str, staged_name: str) -> Response:
        sid = _validate_safe_segment(session_id, "session_id")
        sname = _validate_safe_segment(staged_name, "staged_name")
        ext = Path(sname).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported extension: {ext}")
        images_dir = (staging_dir / sid / "images").resolve()
        img_path = (images_dir / sname).resolve()
        if not _is_within(img_path, images_dir) or not img_path.is_file():
            raise HTTPException(status_code=404, detail="Staged image not found")

        try:
            with Image.open(img_path) as im:
                oriented = ImageOps.exif_transpose(im)
                buf = io.BytesIO()
                if ext in (".jpg", ".jpeg"):
                    if oriented.mode != "RGB":
                        oriented = oriented.convert("RGB")
                    oriented.save(buf, format="JPEG", quality=85)
                    mime = "image/jpeg"
                else:
                    oriented.save(buf, format="PNG")
                    mime = "image/png"
                return Response(
                    content=buf.getvalue(),
                    media_type=mime,
                    headers={"Cache-Control": "private, max-age=3600"},
                )
        except Exception:
            return FileResponse(
                img_path,
                media_type=_media_type_for(ext),
                headers={"Cache-Control": "private, max-age=3600"},
            )

    @app.post("/api/builder/sessions/{session_id}/commit")
    def commit_builder_session(session_id: str) -> Dict[str, Any]:
        draft = _load_draft(session_id)
        t_norm = normalize_tier(draft.tier)
        if not is_known(t_norm) or is_archived(t_norm) or t_norm == "T0":
            raise HTTPException(status_code=400, detail=f"Cannot commit to tier {draft.tier!r}")
        if not _ID_RE.match(draft.deck_id):
            raise HTTPException(status_code=400, detail=f"Invalid deck_id {draft.deck_id!r}")
        if not draft.images:
            raise HTTPException(status_code=400, detail="Upload or import at least one image before committing.")

        img_by_name = {img.staged_name: img for img in draft.images}
        for grp in draft.recipes:
            if not grp.faces:
                raise HTTPException(status_code=400, detail=f"Recipe group {grp.recipe_id!r} has no assigned images.")
            for fname in grp.faces:
                if fname not in img_by_name:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Recipe group {grp.recipe_id!r} references missing image {fname!r}",
                    )

        session_img_dir = (staging_dir / draft.session_id / "images").resolve()
        corp_base = corpus_dir_for(t_norm, root)
        deck_dir = corp_base / draft.deck_id
        deck_dir.mkdir(parents=True, exist_ok=True)

        # Process & sanitize all images -> opaque filenames + GPS stripped + DateTimeOriginal kept
        staged_to_opaque: Dict[str, str] = {}
        images_meta: List[Dict[str, Any]] = []
        non_recipe_images: List[str] = []

        for img in draft.images:
            src_file = (session_img_dir / img.staged_name).resolve()
            if not _is_within(src_file, session_img_dir) or not src_file.is_file():
                raise HTTPException(status_code=400, detail=f"Staged image missing: {img.staged_name}")
            ext = src_file.suffix.lower() or ".jpg"
            opaque_id = f"{secrets.token_hex(6)}{ext}"
            while (deck_dir / opaque_id).exists() or opaque_id in staged_to_opaque.values():
                opaque_id = f"{secrets.token_hex(6)}{ext}"
            sha256, dto = intake_real.process_image(src_file, deck_dir / opaque_id)
            staged_to_opaque[img.staged_name] = opaque_id
            meta_entry: Dict[str, Any] = {
                "image_id": opaque_id,
                "sha256": sha256,
                "modality": img.modality,
                "role": img.role,
                "stock_id": "real",
            }
            if dto:
                meta_entry["date_time_original"] = dto
            images_meta.append(meta_entry)
            if img.role == "distractor":
                non_recipe_images.append(opaque_id)

        # Auto-detect shared multi-recipe images
        face_use_counts: Dict[str, int] = {}
        gt_recipes: List[Dict[str, Any]] = []
        for idx, grp in enumerate(draft.recipes, start=1):
            mapped_faces = [staged_to_opaque[f] for f in grp.faces]
            for mf in mapped_faces:
                face_use_counts[mf] = face_use_counts.get(mf, 0) + 1
            gt_recipes.append({
                "recipe_id": grp.recipe_id or f"r{idx:03d}",
                "faces": mapped_faces,
                "verbatim": [],
                "verbatim_status": "pending",
                "structured": {
                    "title": "",
                    "yield": None,
                    "source_note": None,
                    "ingredients": [],
                    "directions": [],
                    "notes": [],
                },
                "structured_status": "pending_draft",
                "draft_hint": grp.draft_hint.strip() or None,
                "start_region": grp.start_region.strip().lower() or None,
                "difficulty": {
                    "legibility": grp.legibility,
                    "faces": len(mapped_faces),
                },
                "modality": grp.modality,
                "era": grp.era,
                "pairing": "inferred" if grp.pairing_inferred else "explicit",
                "pairing_inferred": grp.pairing_inferred,
                "famous": grp.famous,
                "memorization_risk": grp.memorization_risk,
                "score_policy": grp.score_policy,
                "excluded_reason": grp.excluded_reason.strip() if (grp.score_policy == "exclude" and grp.excluded_reason) else None,
            })

        multi_recipe_flag = any(cnt > 1 for cnt in face_use_counts.values())
        new_deck: Dict[str, Any] = {
            "deck_id": draft.deck_id,
            "deck_type": draft.deck_type,
            "multi_recipe_images": multi_recipe_flag,
            "non_recipe_images": non_recipe_images,
            "images": images_meta,
            "recipes": gt_recipes,
        }

        decks_json_path = corp_base / "DECKS.json"
        intake_real.update_decks_json(decks_json_path, draft.deck_id, len(images_meta))

        vault_file = _resolve_vault_file(t_norm, root, must_exist=False)
        if vault_file.exists():
            gt_doc = _load_gt_doc(vault_file, identity_path)
            decks_list = gt_doc.setdefault("decks", [])
            replaced = False
            for idx, existing in enumerate(decks_list):
                if existing.get("deck_id") == draft.deck_id:
                    decks_list[idx] = new_deck
                    replaced = True
                    break
            if not replaced:
                decks_list.append(new_deck)
            gt_doc["updated"] = _utc_now_iso()
        else:
            gt_doc = {
                "schema": "rb-gt/1",
                "tier": t_norm,
                "created": _utc_now_iso(),
                "generator": {"name": "curation_studio", "version": "1.0"},
                "decks": [new_deck],
            }
        _save_gt_doc(vault_file, gt_doc, recipients_path)

        draft.committed_at = _utc_now_iso()
        _save_draft(draft)

        return {
            "committed": True,
            "tier": t_norm,
            "deck_id": draft.deck_id,
            "images_count": len(images_meta),
            "recipes_count": len(gt_recipes),
            "distractors_count": len(non_recipe_images),
            "multi_recipe_images": multi_recipe_flag,
            "corpus_dir": str(deck_dir),
            "decks_json": str(decks_json_path),
            "vault_file": str(vault_file),
            "suggested_commands": {
                "eval_grouping": (
                    f".venv/bin/python -m evals.harness.run --tier {t_norm} --decks {draft.deck_id} "
                    f"--out evals/reports/{t_norm.lower()}_{draft.deck_id}_batch --batch"
                ),
                "score": (
                    f".venv/bin/python -m evals.score --tier {t_norm} "
                    f"--outputs evals/reports/{t_norm.lower()}_{draft.deck_id}_batch "
                    f"--report evals/reports/{t_norm.lower()}_{draft.deck_id}_batch/score_report --feedback aggregate"
                ),
                "draft_text_gt": (
                    f".venv/bin/python -m evals.curation_t3.draft_structured --from-images "
                    f"--vault-file {vault_file} --corpus-dir {corp_base} --model gemini-4-neon"
                ),
            },
        }

    # -----------------------------------------------------------------------
    # Static UI Mount & Catch-All Guard
    # -----------------------------------------------------------------------
    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/")
    def serve_index() -> Response:
        idx = _STATIC_DIR / "index.html"
        if not idx.is_file():
            return PlainTextResponse("Eval Curation Studio UI assets not found.", status_code=404)
        return FileResponse(idx, media_type="text/html; charset=utf-8")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail=f"API endpoint not found: /{full_path}")
        idx = _STATIC_DIR / "index.html"
        if idx.is_file():
            return FileResponse(idx, media_type="text/html; charset=utf-8")
        raise HTTPException(status_code=404, detail="Not found")

    return app
