"""Focused tests for Phase 1 Wave 4 Exporter Cropped-Region Support & PDF XObject Deduplication."""

from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile
import zlib
from types import SimpleNamespace
from typing import Any, Dict, List

import httpx
import pytest
import yaml
from PIL import Image, ImageDraw

from recipeboxer.exporter.docx_export import DocxExporter, export_recipes_to_docx
from recipeboxer.exporter.google_docs import GoogleDocsExporter
from recipeboxer.exporter.image_utils import (
    crop_image_bytes_to_bbox,
    format_region_caption,
    get_region_for_card,
)
from recipeboxer.exporter.markdown_export import export_recipes_to_markdown
from recipeboxer.exporter.paprika import PaprikaExporter
from recipeboxer.exporter.pdf_export import PdfExporter, export_recipes_to_pdf
from recipeboxer.models.recipe import RecipeSchema


def _make_two_tone_page_jpeg(width: int = 800, height: int = 1000) -> bytes:
    """Creates a synthetic multi-recipe page JPEG (distinct top and bottom halves)."""
    img = Image.new("RGB", (width, height), color=(245, 240, 230))
    draw = ImageDraw.Draw(img)
    # Top half: red header + stripes
    draw.rectangle([40, 40, width - 40, height // 2 - 40], fill=(200, 60, 60))
    # Bottom half: blue header + stripes
    draw.rectangle([40, height // 2 + 40, width - 40, height - 40], fill=(50, 90, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _attach_regions(recipe: RecipeSchema, regions: List[Any]) -> RecipeSchema:
    """Attaches card_regions defensively whether or not RecipeSchema defines the field yet."""
    object.__setattr__(recipe, "card_regions", regions)
    return recipe


def _extract_pdf_streams_text(pdf_bytes: bytes) -> str:
    """Decompresses FlateDecode PDF content streams for text inspection."""
    chunks: List[str] = []
    for match in re.finditer(rb"/Length (\d+) /Filter /FlateDecode >>\nstream\n", pdf_bytes):
        length = int(match.group(1))
        start = match.end()
        raw = pdf_bytes[start : start + length]
        chunks.append(zlib.decompress(raw).decode("latin-1", errors="replace"))
    return "\n".join(chunks)


def test_image_utils_crop_and_defensive_region_access():
    full_bytes = _make_two_tone_page_jpeg(800, 1000)

    # Top-half normalized bbox [ymin, xmin, ymax, xmax]
    cropped_bytes = crop_image_bytes_to_bbox(full_bytes, (0.0, 0.0, 0.45, 1.0), padding_frac=0.025)
    with Image.open(io.BytesIO(cropped_bytes)) as cropped_img:
        cw, ch = cropped_img.size
    assert cw == 800
    assert ch < 600  # ~475px instead of 1000px

    # Degenerate / invalid bboxes return original bytes unchanged
    assert crop_image_bytes_to_bbox(full_bytes, (0.6, 0.1, 0.4, 0.9)) == full_bytes
    assert crop_image_bytes_to_bbox(full_bytes, (0.1, 0.5, 0.8, 0.5)) == full_bytes
    assert crop_image_bytes_to_bbox(full_bytes, (float("nan"), 0.0, 0.5, 1.0)) == full_bytes
    assert crop_image_bytes_to_bbox(b"not-an-image", (0.0, 0.0, 0.5, 1.0)) == b"not-an-image"

    # Duck-typed dict and object region access
    rec_dict = RecipeSchema(recipe_id="r1", title="Dict Region Recipe", card_ids=["page_1"])
    _attach_regions(
        rec_dict,
        [{"region_id": "reg_top", "parent_card_id": "page_1", "bbox": [0.0, 0.0, 0.5, 1.0], "label": "Salsa"}],
    )
    reg_d = get_region_for_card(rec_dict, "page_1")
    assert reg_d is not None
    assert format_region_caption("page_1", reg_d) == "Excerpt from page_1 (Salsa)"
    assert get_region_for_card(rec_dict, "other") is None

    rec_obj = RecipeSchema(recipe_id="r2", title="Obj Region Recipe", card_ids=["page_1"])
    _attach_regions(
        rec_obj,
        [SimpleNamespace(region_id="reg_bot", parent_card_id="page_1", bbox=(0.5, 0.0, 1.0, 1.0), label=None)],
    )
    reg_o = get_region_for_card(rec_obj, "page_1")
    assert reg_o is not None
    assert format_region_caption("page_1", reg_o) == "Excerpt from page_1 [reg_bot]"


def test_pdf_xobject_deduplication_shared_full_page():
    page_bytes = _make_two_tone_page_jpeg(800, 1000)
    r1 = RecipeSchema(
        recipe_id="rec_1",
        title="Recipe One",
        ingredients=["1 cup sugar"],
        directions=["Stir."],
        card_ids=["shared_page"],
    )
    r2 = RecipeSchema(
        recipe_id="rec_2",
        title="Recipe Two",
        ingredients=["2 cups flour"],
        directions=["Bake."],
        card_ids=["shared_page"],
    )

    pdf_bytes = export_recipes_to_pdf([r1, r2], image_resolver=lambda cid: page_bytes)
    assert pdf_bytes.startswith(b"%PDF-1.4")
    # Exactly 1 Image XObject embedded despite 2 recipes referencing the same image
    assert pdf_bytes.count(b"/Subtype /Image") == 1
    streams_text = _extract_pdf_streams_text(pdf_bytes)
    assert streams_text.count("/Im1 Do") == 2


def test_pdf_cropped_regions_and_captions():
    page_bytes = _make_two_tone_page_jpeg(800, 1000)
    r_top = _attach_regions(
        RecipeSchema(
            recipe_id="rec_top",
            title="Top Half Chili",
            ingredients=["1 lb beef"],
            directions=["Simmer."],
            card_ids=["page_01"],
        ),
        [{"region_id": "reg_1", "parent_card_id": "page_01", "bbox": (0.0, 0.0, 0.45, 1.0), "label": "Top Half Chili"}],
    )
    r_bot = _attach_regions(
        RecipeSchema(
            recipe_id="rec_bot",
            title="Bottom Half Cornbread",
            ingredients=["1 cup cornmeal"],
            directions=["Bake."],
            card_ids=["page_01"],
        ),
        [{"region_id": "reg_2", "parent_card_id": "page_01", "bbox": (0.55, 0.0, 1.0, 1.0), "label": "Bottom Half Cornbread"}],
    )

    pdf_bytes = PdfExporter().export_to_bytes([r_top, r_bot], image_resolver=lambda cid: page_bytes)
    assert pdf_bytes.count(b"/Subtype /Image") == 2

    heights = [int(m.group(1)) for m in re.finditer(rb"/Subtype /Image /Width \d+ /Height (\d+)", pdf_bytes)]
    assert len(heights) == 2
    assert all(h < 1000 for h in heights)

    streams_text = _extract_pdf_streams_text(pdf_bytes)
    assert r"Excerpt from page_01 \(Top Half Chili\)" in streams_text
    assert r"Excerpt from page_01 \(Bottom Half Cornbread\)" in streams_text

    # Opt-out flag preserves full-page embedding & deduplicates to 1 XObject
    pdf_uncropped = PdfExporter(crop_multi_recipe_images=False).export_to_bytes(
        [r_top, r_bot],
        image_resolver=lambda cid: page_bytes,
    )
    assert pdf_uncropped.count(b"/Subtype /Image") == 1
    uncropped_heights = [
        int(m.group(1)) for m in re.finditer(rb"/Subtype /Image /Width \d+ /Height (\d+)", pdf_uncropped)
    ]
    assert uncropped_heights == [1000]


def test_docx_cropped_regions_and_dedup():
    page_bytes = _make_two_tone_page_jpeg(800, 1000)

    # Different crops of the same page must NOT collide, while identical full pages deduplicate
    r_top = _attach_regions(
        RecipeSchema(
            recipe_id="rec_top",
            title="Top Soup",
            ingredients=["1 qt broth"],
            directions=["Heat."],
            card_ids=["mag_01"],
        ),
        [{"region_id": "r1", "parent_card_id": "mag_01", "bbox": (0.0, 0.0, 0.4, 1.0), "label": "Top Soup"}],
    )
    r_bot = _attach_regions(
        RecipeSchema(
            recipe_id="rec_bot",
            title="Bottom Salad",
            ingredients=["2 cups greens"],
            directions=["Toss."],
            card_ids=["mag_01"],
        ),
        [{"region_id": "r2", "parent_card_id": "mag_01", "bbox": (0.6, 0.0, 1.0, 1.0), "label": "Bottom Salad"}],
    )

    docx_bytes = export_recipes_to_docx([r_top, r_bot], image_resolver=lambda cid: page_bytes)
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
        media_names = [n for n in zf.namelist() if n.startswith("word/media/")]
        assert len(media_names) == 2
        for mname in media_names:
            with Image.open(io.BytesIO(zf.read(mname))) as im:
                assert im.size[1] < 1000
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert "Excerpt from mag_01 (Top Soup)" in doc_xml
        assert "Excerpt from mag_01 (Bottom Salad)" in doc_xml

    # Identical full pages still deduplicate to 1 media file
    r_full_a = RecipeSchema(recipe_id="fa", title="Full A", ingredients=["1 egg"], directions=["Fry."], card_ids=["card_99"])
    r_full_b = RecipeSchema(recipe_id="fb", title="Full B", ingredients=["2 eggs"], directions=["Poach."], card_ids=["card_99"])
    docx_dedup = DocxExporter().export_to_bytes([r_full_a, r_full_b], image_resolver=lambda cid: page_bytes)
    with zipfile.ZipFile(io.BytesIO(docx_dedup), "r") as zf:
        media_names = [n for n in zf.namelist() if n.startswith("word/media/")]
        assert len(media_names) == 1


def test_paprika_cropped_region():
    page_bytes = _make_two_tone_page_jpeg(800, 1000)
    recipe = _attach_regions(
        RecipeSchema(
            recipe_id="rec_pap",
            title="Left Column Cookies",
            ingredients=["1 cup butter"],
            directions=["Bake at 350F."],
            card_ids=["sheet_02"],
        ),
        [
            SimpleNamespace(
                region_id="reg_left",
                parent_card_id="sheet_02",
                bbox=(0.0, 0.0, 1.0, 0.45),
                label="Left Column Cookies",
            )
        ],
    )

    exporter = PaprikaExporter()
    archive_bytes = exporter.export_to_paprika_bytes([recipe], image_resolver=lambda cid: page_bytes)
    records = PaprikaExporter.decompress_paprika_archive(archive_bytes)
    assert len(records) == 1
    rec_dict = records[0]

    assert rec_dict["photo"] == "sheet_02.jpg"
    decoded = base64.b64decode(rec_dict["photo_data"])
    assert rec_dict["photo_hash"] == hashlib.sha256(decoded).hexdigest()
    with Image.open(io.BytesIO(decoded)) as im:
        w, h = im.size
    assert w < 800
    assert h == 1000
    assert "Excerpt from sheet_02 (Left Column Cookies)" in rec_dict["notes"]


def test_google_docs_cropped_regions_html_and_drive_dedup():
    page_bytes = _make_two_tone_page_jpeg(800, 1000)
    r_top = _attach_regions(
        RecipeSchema(
            recipe_id="rec_g1",
            title="Top Tart",
            ingredients=["1 crust"],
            directions=["Bake."],
            card_ids=["book_p10"],
        ),
        [{"region_id": "reg_a", "parent_card_id": "book_p10", "bbox": (0.0, 0.0, 0.4, 1.0), "label": "Top Tart"}],
    )
    r_bot = _attach_regions(
        RecipeSchema(
            recipe_id="rec_g2",
            title="Bottom Pudding",
            ingredients=["2 cups milk"],
            directions=["Simmer."],
            card_ids=["book_p10"],
        ),
        [{"region_id": "reg_b", "parent_card_id": "book_p10", "bbox": (0.6, 0.0, 1.0, 1.0), "label": "Bottom Pudding"}],
    )

    gdocs = GoogleDocsExporter()
    html_out = gdocs.export_to_html([r_top, r_bot], image_resolver=lambda cid: page_bytes)
    b64_matches = re.findall(r'data:image/jpeg;base64,([A-Za-z0-9+/=]+)', html_out)
    assert len(b64_matches) == 2
    for b64_img in b64_matches:
        with Image.open(io.BytesIO(base64.b64decode(b64_img))) as im:
            assert im.size[1] < 1000
    assert "Excerpt from book_p10 (Top Tart)" in html_out
    assert "Excerpt from book_p10 (Bottom Pudding)" in html_out

    # Drive upload should upload 2 distinct crops (not collide on cid='book_p10')
    uploaded_names: List[str] = []
    batch_payloads: List[Dict[str, Any]] = []
    upload_counter = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upload_counter
        url_str = str(request.url)
        if "drive/v3/files" in url_str and request.method == "GET":
            return httpx.Response(200, json={"files": [{"id": "folder_1", "name": "RecipeBoxer Scans"}]})
        if "upload/drive/v3/files" in url_str and request.method == "POST":
            upload_counter += 1
            m = re.search(rb'"name":\s*"([^"]+)"', request.content)
            if m:
                uploaded_names.append(m.group(1).decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "id": f"file_{upload_counter}",
                    "webContentLink": f"https://drive.google.com/uc?id=file_{upload_counter}",
                },
            )
        if "permissions" in url_str and request.method == "POST":
            return httpx.Response(200, json={"id": "perm_1"})
        if "docs.googleapis.com/v1/documents" in url_str and not url_str.endswith(":batchUpdate"):
            return httpx.Response(200, json={"documentId": "doc_123"})
        if ":batchUpdate" in url_str and request.method == "POST":
            import json as _json

            batch_payloads.append(_json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"replies": []})
        return httpx.Response(404, json={"error": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = gdocs.create_google_document(
        access_token="ya29.test_token",
        recipes=[r_top, r_bot],
        image_resolver=lambda cid: page_bytes,
        http_client=client,
    )
    assert res["document_id"] == "doc_123"
    assert len(uploaded_names) == 2
    assert uploaded_names[0] != uploaded_names[1]
    inline_uris = [
        r["insertInlineImage"]["uri"]
        for r in batch_payloads[0]["requests"]
        if "insertInlineImage" in r
    ]
    assert inline_uris == [
        "https://drive.google.com/uc?id=file_1",
        "https://drive.google.com/uc?id=file_2",
    ]


def test_obsidian_markdown_shared_wikilink_and_source_regions():
    r1 = _attach_regions(
        RecipeSchema(
            recipe_id="rec_md1",
            title="Top Brownies",
            ingredients=["1 cup cocoa"],
            directions=["Bake."],
            card_ids=["cookbook_p42"],
        ),
        [
            {
                "region_id": "reg_top",
                "parent_card_id": "cookbook_p42",
                "bbox": (0.0, 0.0, 0.5, 1.0),
                "label": "Top Brownies",
                "role": "RECIPE_REGION",
            }
        ],
    )
    r2 = _attach_regions(
        RecipeSchema(
            recipe_id="rec_md2",
            title="Bottom Blondies",
            ingredients=["1 cup brown sugar"],
            directions=["Bake."],
            card_ids=["cookbook_p42"],
        ),
        [
            {
                "region_id": "reg_bot",
                "parent_card_id": "cookbook_p42",
                "bbox": (0.5, 0.0, 1.0, 1.0),
                "label": "Bottom Blondies",
            }
        ],
    )

    md_1 = export_recipes_to_markdown(r1, use_wikilinks=True)
    md_2 = export_recipes_to_markdown(r2, use_wikilinks=True)

    # Both reference the single shared full-page wikilink (zero vault duplication)
    assert "![[cookbook_p42.jpg]]" in md_1
    assert "![[cookbook_p42.jpg]]" in md_2

    # Region caption appears below the embed
    assert "*Excerpt from cookbook_p42 (Top Brownies)*" in md_1
    assert "*Excerpt from cookbook_p42 (Bottom Blondies)*" in md_2

    # Parse YAML frontmatter to verify source_regions metadata
    fm_match = re.match(r"^---\n(.*?)\n---\n", md_1, re.DOTALL)
    assert fm_match is not None
    fm_data = yaml.safe_load(fm_match.group(1))
    assert "source_regions" in fm_data
    assert len(fm_data["source_regions"]) == 1
    assert fm_data["source_regions"][0]["region_id"] == "reg_top"
    assert fm_data["source_regions"][0]["parent_card_id"] == "cookbook_p42"
    assert fm_data["source_regions"][0]["bbox"] == [0.0, 0.0, 0.5, 1.0]
    assert fm_data["source_regions"][0]["label"] == "Top Brownies"
