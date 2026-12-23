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
from evals.curation_studio.server import BuilderRecipeGroup, create_app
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


def test_inline_structured_gt_editor_updates_vault_cleanly(tmp_path: Path, patched_vault: None) -> None:
    repo = tmp_path / "repo"
    _seed_fake_t3_repo(repo)
    fb = tmp_path / "external_fb"
    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    upd = client.post(
        "/api/spotcheck/update-structured",
        json={
            "tier": "T3",
            "deck_id": "d01",
            "recipe_id": "r002",
            "structured_status": "verified",
            "structured": {
                "title": "Golden Corn Fritters",
                "yield": "12 fritters",
                "source_note": "Aunt Mae, 1941",
                "ingredients": [
                    {"raw": "2 cups corn", "quantity": "2", "unit": "cups", "item": "corn", "section": None},
                    {
                        "raw": "1 tsp salt",
                        "quantity": "1",
                        "unit": "tsp",
                        "item": "salt",
                        "section": None,
                        "note": "from directions",
                    },
                ],
                "directions": ["Mix corn and salt.", "Fry in butter until crisp."],
                "notes": ["Best served warm."],
            },
        },
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["saved"] is True
    assert body["structured_status"] == "verified"

    vault_doc = json.loads((repo / "evals" / "vault" / "t3.gt.enc").read_text(encoding="utf-8"))
    by_id = {r["recipe_id"]: r for r in vault_doc["decks"][0]["recipes"]}
    r2 = by_id["r002"]
    assert r2["structured_status"] == "verified"
    assert r2["structured"]["title"] == "Golden Corn Fritters"
    assert r2["structured"]["yield"] == "12 fritters"
    assert len(r2["structured"]["ingredients"]) == 2
    assert r2["structured"]["ingredients"][1]["note"] == "from directions"


def test_final_output_review_compare_filters_and_feedback_persistence(tmp_path: Path, patched_vault: None) -> None:
    repo = tmp_path / "repo"
    _seed_fake_t3_repo(repo)
    fb = tmp_path / "external_fb"

    run_dir = repo / "evals" / "reports" / "test_phase3_run"
    run_dir.mkdir(parents=True, exist_ok=True)
    outputs_payload = {
        "schema": "rb-eval/1",
        "run_id": "run_test_01",
        "tier": "T3",
        "status": "ok",
        "decks": [
            {
                "deck_id": "d01",
                "status": "ok",
                "recipes": [
                    {
                        "pred_id": "p_honey",
                        "image_ids": ["aaa111.jpg", "bbb222.jpg"],
                        "confidence": 0.91,
                        "recipe": {
                            "title": "Honey Cake",
                            "sections": [
                                {
                                    "name": None,
                                    "ingredients": [
                                        {
                                            "original_text": "1 cup honey",
                                            "quantity": "1",
                                            "unit": "cup",
                                            "item": "honey",
                                            "normalized_text": "1 cup honey",
                                            "normalized_quantity": 1.0,
                                            "normalized_unit": "cup",
                                        }
                                    ],
                                    "steps": [{"original_text": "Bake 45 min at 350F."}],
                                }
                            ],
                            "warnings": [],
                            "notes": [],
                        },
                    },
                    {
                        "pred_id": "p_extra",
                        "image_ids": ["ccc333.jpg"],
                        "confidence": 0.44,
                        "recipe": {
                            "title": "Mystery Jam",
                            "sections": [
                                {
                                    "name": None,
                                    "ingredients": [{"original_text": "2 lb plums"}],
                                    "steps": [{"original_text": "Simmer 1 hour."}],
                                }
                            ],
                            "warnings": [{"code": "MODEL_DISAGREEMENT", "message": "Check plums"}],
                            "notes": [],
                        },
                    },
                ],
            }
        ],
    }
    (run_dir / "outputs.json").write_text(json.dumps(outputs_payload), encoding="utf-8")

    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    # Path traversal blocked
    assert client.get("/api/outputs/compare?run=..%2F..%2Fetc").status_code == 400

    runs = client.get("/api/outputs/runs").json()
    assert len(runs["runs"]) == 1
    assert runs["runs"][0]["run"] == "test_phase3_run"

    cmp_all = client.get("/api/outputs/compare?run=test_phase3_run&deck_id=d01&filter_mode=all").json()
    assert cmp_all["counts"]["matched"] == 1
    assert cmp_all["counts"]["unmatched"] == 1
    assert cmp_all["counts"]["omitted"] == 1

    cmp_unmatched = client.get("/api/outputs/compare?run=test_phase3_run&deck_id=d01&filter_mode=unmatched").json()
    assert len(cmp_unmatched["items"]) == 1
    assert cmp_unmatched["items"][0]["pred"]["pred_id"] == "p_extra"

    # Save an output review note strictly outside repo_root
    matched_item = next(i for i in cmp_all["items"] if i["match_status"] == "matched")
    assert matched_item["metrics"]["qty_unit_match"] is not None
    rev_res = client.post(
        "/api/outputs/review",
        json={
            "run": "test_phase3_run",
            "tier": "T3",
            "deck_id": "d01",
            "item_key": matched_item["item_key"],
            "verdict": "Needs_Work",
            "tags": ["ditto_issue"],
            "notes": "Verify honey cake unit expansion",
        },
    )
    assert rev_res.status_code == 200
    assert not any(repo.rglob("*output__*reviews.json"))
    md_out = client.get("/api/outputs/export?run=test_phase3_run&tier=T3&deck_id=d01").text
    assert "ditto_issue" in md_out
    assert "Verify honey cake unit expansion" in md_out


def test_final_output_review_isolates_excluded_gold_predictions(tmp_path: Path, patched_vault: None) -> None:
    repo = tmp_path / "repo"
    _seed_fake_t3_repo(repo)
    fb = tmp_path / "external_fb"

    # Mark r002 as excluded due to memorization_probe and add a prediction on its card + unrelated card
    v_path = repo / "evals" / "vault" / "t3.gt.enc"
    gt_doc = json.loads(v_path.read_text(encoding="utf-8"))
    gt_doc["decks"][0]["recipes"][1]["excluded_reason"] = "memorization_probe_match (overlap: 0.75)"
    v_path.write_bytes(json.dumps(gt_doc).encode("utf-8"))

    run_dir = repo / "evals" / "reports" / "test_excl_run"
    run_dir.mkdir(parents=True, exist_ok=True)
    outputs_payload = {
        "schema": "rb-eval/1",
        "run_id": "run_excl_01",
        "tier": "T3",
        "status": "ok",
        "decks": [
            {
                "deck_id": "d01",
                "status": "ok",
                "recipes": [
                    {
                        "pred_id": "p_excl",
                        "image_ids": ["ccc333.jpg"],
                        "confidence": 0.90,
                        "recipe": {
                            "title": "Honey Cake",
                            "sections": [{"name": None, "ingredients": [{"original_text": "1 cup honey"}], "steps": [{"original_text": "Bake."}]}],
                        },
                    }
                ],
            }
        ],
    }
    (run_dir / "outputs.json").write_text(json.dumps(outputs_payload), encoding="utf-8")

    client = TestClient(create_app(repo_root=repo, feedback_dir=fb))
    cmp_all = client.get("/api/outputs/compare?run=test_excl_run&deck_id=d01&filter_mode=all").json()
    # p_excl must NOT cross-match r001 (on aaa111/bbb222); r001 is omitted and p_excl is excluded_gold
    assert cmp_all["counts"]["excluded"] == 1
    assert cmp_all["counts"]["matched"] == 0
    assert cmp_all["counts"]["omitted"] == 1

    cmp_excl = client.get("/api/outputs/compare?run=test_excl_run&deck_id=d01&filter_mode=excluded").json()
    assert len(cmp_excl["items"]) == 1
    assert cmp_excl["items"][0]["match_status"] == "excluded_gold"
    assert cmp_excl["items"][0]["gold"]["recipe_id"] == "r002"


def test_cli_build_studio_url_and_deep_link_flags(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert studio_cli.build_studio_url("127.0.0.1", 8765) == "http://127.0.0.1:8765"

    out_url = studio_cli.build_studio_url(
        "127.0.0.1",
        8765,
        run="phase3_t3_batch",
        deck="d01",
        filter_mode="low_score",
    )
    assert out_url == "http://127.0.0.1:8765/?tab=outputs&run=phase3_t3_batch&deck=d01&filter=low_score"

    sc_url = studio_cli.build_studio_url(
        "127.0.0.1",
        8765,
        tab="spotcheck",
        tier="t3",
        deck="d01",
        mode="all",
        item="r016",
    )
    assert sc_url == "http://127.0.0.1:8765/?tab=spotcheck&tier=T3&deck=d01&mode=all&item=r016"

    builder_url = studio_cli.build_studio_url("127.0.0.1", 8765, session="sess_1")
    assert builder_url == "http://127.0.0.1:8765/?tab=builder&session=sess_1"

    opened_urls: List[str] = []
    uvicorn_calls: List[tuple[Any, str, int]] = []
    monkeypatch.setattr(studio_cli, "create_app", lambda **kwargs: "fake-app")
    monkeypatch.setattr(studio_cli.webbrowser, "open", lambda u: opened_urls.append(u) or True)
    monkeypatch.setattr(
        studio_cli.uvicorn,
        "run",
        lambda app, host, port, log_level="info": uvicorn_calls.append((app, host, port)),
    )

    rc = studio_cli.main(["--open", "--run", "phase3_t3_batch", "--deck", "d01", "--filter", "all"])
    assert rc == 0
    expected = "http://127.0.0.1:8765/?tab=outputs&run=phase3_t3_batch&deck=d01&filter=all"
    assert opened_urls == [expected]
    assert uvicorn_calls == [("fake-app", "127.0.0.1", 8765)]
    assert expected in capsys.readouterr().out


def test_builder_start_region_validation_persistence_commit_and_backcompat(
    tmp_path: Path, patched_vault: None
) -> None:
    # 1. Model-level normalization & validation
    for raw, expected in [
        ("", ""),
        (None, ""),
        ("  TOP ", "top"),
        ("Middle", "middle"),
        ("bottom", "bottom"),
        (" LEFT", "left"),
        ("right ", "right"),
    ]:
        grp = BuilderRecipeGroup(recipe_id="r001", faces=["a.jpg"], start_region=raw)  # type: ignore[arg-type]
        assert grp.start_region == expected

    with pytest.raises(ValueError, match="Invalid start_region"):
        BuilderRecipeGroup(recipe_id="r001", faces=["a.jpg"], start_region="diagonal")

    # 2. End-to-end draft persistence, backwards-compatible load, commit, and spotcheck exposure
    repo = tmp_path / "repo"
    (repo / "evals" / "vault").mkdir(parents=True, exist_ok=True)
    fb = tmp_path / "external_fb"

    app = create_app(repo_root=repo, feedback_dir=fb)
    client = TestClient(app)

    sess = client.post(
        "/api/builder/sessions",
        json={"tier": "T4", "deck_id": "d_regions", "deck_type": "real_user"},
    ).json()
    sid = sess["session_id"]

    up = client.post(
        f"/api/builder/sessions/{sid}/upload",
        files=[
            ("files", ("page1.jpg", _make_jpeg_bytes((245, 240, 230)), "image/jpeg")),
            ("files", ("page2.jpg", _make_jpeg_bytes((235, 230, 220)), "image/jpeg")),
        ],
    )
    assert up.status_code == 200
    draft = up.json()["draft"]
    img1, img2 = [i["staged_name"] for i in draft["images"]]

    # Simulate an older draft.json on disk that omits start_region completely
    legacy_draft = dict(draft)
    legacy_draft["recipes"] = [
        {
            "recipe_id": "r001",
            "faces": [img1],
            "draft_hint": "Legacy Cake",
            "modality": "HANDWRITTEN",
            "legibility": "good",
            "era": "undated",
        }
    ]
    draft_file = fb / "staging" / sid / "draft.json"
    draft_file.write_text(json.dumps(legacy_draft), encoding="utf-8")

    loaded = client.get(f"/api/builder/sessions/{sid}")
    assert loaded.status_code == 200
    assert loaded.json()["recipes"][0]["start_region"] == ""

    # Invalid start_region rejected by PUT
    bad_draft = loaded.json()
    bad_draft["recipes"][0]["start_region"] = "center-ish"
    assert client.put(f"/api/builder/sessions/{sid}", json=bad_draft).status_code == 422

    # Save multi-recipe + multi-face groups with start_region (including casing/whitespace) and empty
    good_draft = loaded.json()
    good_draft["recipes"] = [
        {
            "recipe_id": "r001",
            "faces": [img1],
            "draft_hint": "  Top Soup  ",
            "start_region": "  TOP ",
            "modality": "PRINTED",
            "legibility": "good",
            "era": "1970s",
        },
        {
            "recipe_id": "r002",
            "faces": [img1, img2],
            "draft_hint": "Bottom Stew",
            "start_region": "bottom",
            "modality": "HANDWRITTEN",
            "legibility": "fair",
            "era": "1970s",
        },
        {
            "recipe_id": "r003",
            "faces": [img2],
            "draft_hint": "   ",
            "start_region": "",
            "modality": "TYPEWRITTEN",
            "legibility": "good",
            "era": "undated",
        },
    ]
    put_res = client.put(f"/api/builder/sessions/{sid}", json=good_draft)
    assert put_res.status_code == 200
    assert put_res.json()["recipes"][0]["start_region"] == "top"
    assert put_res.json()["recipes"][1]["start_region"] == "bottom"
    assert put_res.json()["recipes"][2]["start_region"] == ""

    # Reload from disk to confirm persistence
    reloaded = client.get(f"/api/builder/sessions/{sid}").json()
    assert [r["start_region"] for r in reloaded["recipes"]] == ["top", "bottom", ""]

    # Commit and inspect encrypted vault JSON
    commit_res = client.post(f"/api/builder/sessions/{sid}/commit")
    assert commit_res.status_code == 200

    gt_doc = json.loads((repo / "evals" / "vault" / "t4.gt.enc").read_text(encoding="utf-8"))
    by_id = {r["recipe_id"]: r for r in gt_doc["decks"][0]["recipes"]}
    assert by_id["r001"]["draft_hint"] == "Top Soup"
    assert by_id["r001"]["start_region"] == "top"
    assert by_id["r002"]["draft_hint"] == "Bottom Stew"
    assert by_id["r002"]["start_region"] == "bottom"
    assert by_id["r003"]["draft_hint"] is None
    assert by_id["r003"]["start_region"] is None

    # Spot-Check API exposes start_region cleanly without breaking existing contract
    sc = client.get("/api/spotcheck/recipes?tier=T4&deck_id=d_regions&mode=all")
    assert sc.status_code == 200
    sc_by_id = {item["recipe_id"]: item for item in sc.json()["items"]}
    assert sc_by_id["r001"]["draft_hint"] == "Top Soup"
    assert sc_by_id["r001"]["start_region"] == "top"
    assert sc_by_id["r002"]["start_region"] == "bottom"
    assert sc_by_id["r003"]["start_region"] is None
