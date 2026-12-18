"""Offline tests for Eval Curation Studio (spot-check reviewer + eval set builder).

Hermetic: uses temporary repo_root + external feedback_dir and monkeypatches
evals.vault encrypt/decrypt (identity/json pass-through) so no real age keys
or real vaults are read.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any, Dict, List

from fastapi.testclient import TestClient
from PIL import ExifTags, Image
import pytest

from evals import vault
from evals.curation_studio import __main__ as studio_cli
from evals.curation_studio.server import create_app
from evals.scoring.evaluator import score_evaluation


def _make_jpeg_bytes(color=(245, 240, 225), *, size=(160, 120), with_exif_gps: bool = False, dto: str | None = None) -> bytes:
    im = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    if with_exif_gps or dto:
        exif = Image.Exif()
        if dto:
            exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
            exif_ifd[ExifTags.Base.DateTimeOriginal] = dto
        if with_exif_gps:
            gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            gps_ifd[1] = "N"
            gps_ifd[2] = (38.0, 53.0, 0.0)
        im.save(buf, format="JPEG", exif=exif, quality=90)
    else:
        im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


@pytest.fixture
def patched_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replaces age encryption with transparent pass-through bytes in temporary dirs."""
    monkeypatch.setattr(vault, "decrypt_bytes", lambda data, identity_path=None: data)
    monkeypatch.setattr(vault, "encrypt_bytes", lambda data, recipients_path=None: data)


def _seed_fake_t3_repo(repo_root: Path) -> None:
    corpus_d01 = repo_root / "evals" / "corpora" / "t3" / "d01"
    corpus_d01.mkdir(parents=True, exist_ok=True)
    for img_id in ("aaa111.jpg", "bbb222.jpg", "ccc333.jpg"):
        (corpus_d01 / img_id).write_bytes(_make_jpeg_bytes())

    gt_doc = {
        "schema": "rb-gt/1",
        "tier": "T3",
        "created": "2026-10-16T00:00:00Z",
        "decks": [
            {
                "deck_id": "d01",
                "deck_type": "real_modern",
                "images": [
                    {"image_id": "aaa111.jpg", "modality": "HANDWRITTEN"},
                    {"image_id": "bbb222.jpg", "modality": "HANDWRITTEN"},
                    {"image_id": "ccc333.jpg", "modality": "TYPED"},
                ],
                "recipes": [
                    {
                        "recipe_id": "r001",
                        "faces": ["aaa111.jpg", "bbb222.jpg"],
                        "verbatim": ["Honey Cake\n1 cup honey", "Bake 45 min at 350F."],
                        "structured": {
                            "title": "Honey Cake",
                            "yield": "1 loaf",
                            "source_note": None,
                            "ingredients": [
                                {"raw": "1 cup honey", "quantity": "1", "unit": "cup", "item": "honey", "section": None}
                            ],
                            "directions": ["Bake 45 min at 350F."],
                            "notes": [],
                        },
                        "structured_status": "drafted_unreviewed",
                        "difficulty": {"legibility": "good", "faces": 2},
                        "score_policy": "score",
                    },
                    {
                        "recipe_id": "r002",
                        "faces": ["ccc333.jpg"],
                        "verbatim": ["Corn Fritters\n2 cups corn"],
                        "structured": {
                            "title": "Corn Fritters",
                            "yield": None,
                            "source_note": None,
                            "ingredients": [
                                {"raw": "2 cups corn", "quantity": "2", "unit": "cups", "item": "corn", "section": None}
                            ],
                            "directions": ["Fry in butter."],
                            "notes": [],
                        },
                        "structured_status": "drafted_unreviewed",
                        "difficulty": {"legibility": "fair", "faces": 1},
                        "score_policy": "score",
                    },
                ],
            }
        ],
    }
    v_dir = repo_root / "evals" / "vault"
    v_dir.mkdir(parents=True, exist_ok=True)
    (v_dir / "t3.gt.enc").write_bytes(json.dumps(gt_doc).encode("utf-8"))


# ---------------------------------------------------------------------------
# Security & Static Assets Guards
# ---------------------------------------------------------------------------
def test_refuses_feedback_dir_inside_repo_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    inside = repo / ".cache_bad"
    with pytest.raises(ValueError, match="OUTSIDE repository root"):
        create_app(repo_root=repo, feedback_dir=inside)


def test_serves_static_ui_and_guards_unknown_api_routes(tmp_path: Path, patched_vault: None) -> None:
    repo = tmp_path / "repo"
    _seed_fake_t3_repo(repo)
    fb = tmp_path / "external_fb"
    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "RecipeBoxer Eval Studio" in r_idx.text

    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/api/does-not-exist").status_code == 404


def test_rejects_path_traversal_and_archived_tier(tmp_path: Path, patched_vault: None) -> None:
    repo = tmp_path / "repo"
    _seed_fake_t3_repo(repo)
    fb = tmp_path / "external_fb"
    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    assert client.get("/api/spotcheck/image/T3/d01/..%2F..%2Fsecret.jpg").status_code in (400, 404)
    assert client.get("/api/spotcheck/image/T3/d01/..secret.jpg").status_code == 400
    assert client.get("/api/spotcheck/recipes?tier=T3A&deck_id=d01").status_code == 400
    r_arch = client.post("/api/builder/sessions", json={"tier": "T3A", "deck_id": "d01"})
    assert r_arch.status_code == 400


# ---------------------------------------------------------------------------
# Spot-Check Reviewer Workflow
# ---------------------------------------------------------------------------
def test_spotcheck_review_persistence_export_and_vault_apply(tmp_path: Path, patched_vault: None) -> None:
    repo = tmp_path / "repo"
    _seed_fake_t3_repo(repo)
    fb = tmp_path / "external_fb"
    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    tiers = client.get("/api/spotcheck/tiers").json()
    assert len(tiers["tiers"]) == 1
    assert tiers["tiers"][0]["tier"] == "T3"

    all_res = client.get("/api/spotcheck/recipes?tier=T3&deck_id=d01&mode=all").json()
    assert all_res["counts"]["total"] == 2
    assert len(all_res["items"]) == 2

    img_res = client.get("/api/spotcheck/image/T3/d01/aaa111.jpg")
    assert img_res.status_code == 200
    assert img_res.headers["content-type"].startswith("image/jpeg")

    # Save 1 Approved and 1 Needs_Edits review
    r1 = client.post(
        "/api/spotcheck/review",
        json={
            "tier": "T3",
            "deck_id": "d01",
            "recipe_id": "r001",
            "overall": "Approved",
            "notes": "Clean pairing & parse",
        },
    )
    assert r1.status_code == 200
    assert r1.json()["counts"]["approved"] == 1

    r2 = client.post(
        "/api/spotcheck/review",
        json={
            "tier": "T3",
            "deck_id": "d01",
            "recipe_id": "r002",
            "field_verdicts": {"ingredients": "Wrong"},
            "problem_tags": ["ocr_misread", "omitted_line"],
            "overall": "Needs_Edits",
            "notes": "Missing 1 tsp salt",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["counts"]["needs_edits"] == 1

    # Persisted strictly outside repo_root
    reviews_json = fb / "reviews" / "T3_d01_reviews.json"
    assert reviews_json.exists()
    assert not any(repo.rglob("*reviews.json"))

    # Markdown feedback export lists flagged item AND Approved items that carry notes/tags
    md = client.get("/api/spotcheck/export?tier=T3&deck_id=d01&format=markdown").text
    assert "Approved:** 1" in md
    assert "Needs Edits:** 1" in md
    assert "## Flagged / Problem Recipes" in md
    assert "`r002`" in md
    assert "ocr_misread" in md
    assert "Missing 1 tsp salt" in md
    assert "## Approved Recipes with Notes / Tags" in md
    assert "`r001`" in md
    assert "Clean pairing & parse" in md

    # Also verify all-Approved export still surfaces notes/tags when present
    r2_approved = client.post(
        "/api/spotcheck/review",
        json={
            "tier": "T3",
            "deck_id": "d01",
            "recipe_id": "r002",
            "problem_tags": ["omitted_line"],
            "overall": "Approved",
            "notes": "Hidden ingredient mentioned only in steps",
        },
    )
    assert r2_approved.status_code == 200
    md_all_approved = client.get("/api/spotcheck/export?tier=T3&deck_id=d01&format=markdown").text
    assert "All reviewed recipes were marked **Approved** (see notes below)." in md_all_approved
    assert "## Approved Recipes with Notes / Tags" in md_all_approved
    assert "Hidden ingredient mentioned only in steps" in md_all_approved
    assert "omitted_line" in md_all_approved

    # Restore r002 Needs_Edits before apply-status assertion
    client.post(
        "/api/spotcheck/review",
        json={
            "tier": "T3",
            "deck_id": "d01",
            "recipe_id": "r002",
            "field_verdicts": {"ingredients": "Wrong"},
            "problem_tags": ["ocr_misread", "omitted_line"],
            "overall": "Needs_Edits",
            "notes": "Missing 1 tsp salt",
        },
    )

    # Apply verdicts back into encrypted vault in memory
    applied = client.post("/api/spotcheck/apply-status", json={"tier": "T3", "deck_id": "d01"})
    assert applied.status_code == 200
    assert applied.json()["updated"] == 2
    assert applied.json()["approved"] == 1
    assert applied.json()["needs_edits"] == 1

    vault_doc = json.loads((repo / "evals" / "vault" / "t3.gt.enc").read_text(encoding="utf-8"))
    by_id = {r["recipe_id"]: r for r in vault_doc["decks"][0]["recipes"]}
    assert by_id["r001"]["structured_status"] == "verified"
    assert by_id["r002"]["structured_status"] == "needs_edits"
    assert by_id["r002"]["spotcheck_review"]["notes"] == "Missing 1 tsp salt"


# ---------------------------------------------------------------------------
# Eval Set Builder Workflow (no recipe transcription required)
# ---------------------------------------------------------------------------
def test_builder_upload_folder_import_grouping_and_scorer_compatibility(
    tmp_path: Path, patched_vault: None
) -> None:
    repo = tmp_path / "repo"
    (repo / "evals" / "vault").mkdir(parents=True, exist_ok=True)
    fb = tmp_path / "external_fb"

    # Folder with 2 photos carrying GPS (must be stripped) and DateTimeOriginal (must be kept)
    src_folder = tmp_path / "phone_roll"
    src_folder.mkdir()
    (src_folder / "IMG_001.jpg").write_bytes(
        _make_jpeg_bytes((240, 230, 210), with_exif_gps=True, dto="2026:11:01 10:15:00")
    )
    (src_folder / "IMG_002.jpg").write_bytes(
        _make_jpeg_bytes((235, 225, 205), with_exif_gps=True, dto="2026:11:01 10:15:08")
    )

    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    sess = client.post(
        "/api/builder/sessions",
        json={"tier": "T4", "deck_id": "d_family", "deck_type": "real_user"},
    ).json()
    sid = sess["session_id"]

    # Import 2 images from folder + upload 2 images via multipart (1 multi-recipe, 1 distractor)
    imp = client.post(f"/api/builder/sessions/{sid}/import-folder", json={"folder_path": str(src_folder)})
    assert imp.status_code == 200
    assert len(imp.json()["added"]) == 2
    assert imp.json()["added"][0]["date_time_original"] == "2026:11:01 10:15:00"

    up = client.post(
        f"/api/builder/sessions/{sid}/upload",
        files=[
            ("files", ("page_split.png", _make_jpeg_bytes((250, 250, 250)), "image/jpeg")),
            ("files", ("grocery_note.jpg", _make_jpeg_bytes((220, 220, 200)), "image/jpeg")),
        ],
    )
    assert up.status_code == 200
    draft = up.json()["draft"]
    assert len(draft["images"]) == 4

    img1, img2, page_img, dist_img = [i["staged_name"] for i in draft["images"]]
    # Check image preview endpoint works
    assert client.get(f"/api/builder/sessions/{sid}/image/{img1}").status_code == 200

    # Mark grocery note as distractor; build 1 two-card recipe + 2 recipes sharing page_img
    draft["images"][3]["role"] = "distractor"
    draft["recipes"] = [
        {
            "recipe_id": "r001",
            "faces": [img1, img2],
            "draft_hint": "Grandma Gingerbread",
            "modality": "HANDWRITTEN",
            "legibility": "good",
            "era": "1950s",
            "pairing_inferred": False,
        },
        {
            "recipe_id": "r002",
            "faces": [page_img],
            "draft_hint": "Top Salad",
            "modality": "PRINTED",
            "legibility": "good",
            "era": "1970s",
        },
        {
            "recipe_id": "r003",
            "faces": [page_img],
            "draft_hint": "Bottom Dressing",
            "modality": "PRINTED",
            "legibility": "good",
            "era": "1970s",
        },
    ]
    put_res = client.put(f"/api/builder/sessions/{sid}", json=draft)
    assert put_res.status_code == 200

    # Commit & encrypt eval set
    committed = client.post(f"/api/builder/sessions/{sid}/commit")
    assert committed.status_code == 200
    cdata = committed.json()
    assert cdata["tier"] == "T4"
    assert cdata["deck_id"] == "d_family"
    assert cdata["images_count"] == 4
    assert cdata["recipes_count"] == 3
    assert cdata["distractors_count"] == 1
    assert cdata["multi_recipe_images"] is True

    # Verify opaque corpus images stripped GPS while keeping DateTimeOriginal
    corp_imgs = sorted((repo / "evals" / "corpora" / "t4" / "d_family").iterdir())
    assert len(corp_imgs) == 4
    for p in corp_imgs:
        assert not p.name.startswith("IMG_")
        with Image.open(p) as im:
            exif = im.getexif()
            assert ExifTags.IFD.GPSInfo not in exif

    # Verify public DECKS.json updated
    decks_meta = json.loads((repo / "evals" / "corpora" / "t4" / "DECKS.json").read_text(encoding="utf-8"))
    assert decks_meta == [{"deck_id": "d_family", "n_images": 4}]

    # Verify resulting encrypted GT evaluates cleanly with evals.scoring.evaluator (grouping scored, extraction N/A)
    gt_doc = json.loads((repo / "evals" / "vault" / "t4.gt.enc").read_text(encoding="utf-8"))
    deck_gt = gt_doc["decks"][0]
    r001_faces = deck_gt["recipes"][0]["faces"]
    page_face = deck_gt["recipes"][1]["faces"][0]
    perfect_pred = {
        "tier": "T4",
        "status": "ok",
        "decks": [
            {
                "deck_id": "d_family",
                "recipes": [
                    {"pred_id": "p1", "image_ids": r001_faces, "confidence": 0.9},
                    {"pred_id": "p2", "image_ids": [page_face], "confidence": 0.9},
                    {"pred_id": "p3", "image_ids": [page_face], "confidence": 0.9},
                ],
            }
        ],
    }
    report = score_evaluation(perfect_pred, gt_doc)
    assert report["metrics"]["grouping"]["bcubed_f1"] == 1.0
    assert report["metrics"]["grouping_detail"]["distractor_rejection_rate"] == 1.0
    assert report["metrics"]["grouping_detail"]["recipe_set_exact_acc"] == 1.0
    assert report["metrics"]["extraction"]["status"] == "not_available"


def test_cli_help_exits_zero() -> None:
    with pytest.raises(SystemExit) as exc_info:
        studio_cli.main(["--help"])
    assert exc_info.value.code == 0
