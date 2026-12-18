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
from pydantic import BaseModel, Field

from evals import intake_real, vault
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


class BuilderRecipeGroup(BaseModel):
    recipe_id: str
    faces: List[str] = Field(default_factory=list)
    draft_hint: str = ""
    modality: str = "HANDWRITTEN"
    legibility: str = "good"
    era: str = "undated"
    pairing_inferred: bool = False
    famous: bool = False
    memorization_risk: bool = False
    score_policy: Literal["score", "exclude"] = "score"
    excluded_reason: Optional[str] = None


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
