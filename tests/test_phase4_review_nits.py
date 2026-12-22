"""Unit tests for Phase 4 manual review fixes (crossed-out lines, multi-recipe anchor, multi-recipe excluded scoring)."""

from __future__ import annotations

from recipeboxer.correlation.engine import _is_candidate_anchor
from recipeboxer.extraction.structure import _postprocess_recipe
from recipeboxer.extraction.transcribe import FaceTranscript, Transcript
from recipeboxer.models.domain import CardRole, VisualFingerprint
from recipeboxer.models.recipe import IngredientLine, Legibility, Recipe, RecipeSection, Step
from evals.scoring.evaluator import score_evaluation


def test_postprocess_drops_crossed_out_ingredients_and_strips_inline_spans() -> None:
    recipe = Recipe(
        recipe_id="rec_test_crossed",
        title="Oatmeal Cookies",
        sections=[
            RecipeSection(
                name=None,
                ingredients=[
                    IngredientLine(original_text="1 egg", item="egg", quantity="1", source_face=0),
                    IngredientLine(
                        original_text="[crossed out: 1/4 soda]",
                        item="soda",
                        quantity="1/4",
                        source_face=0,
                    ),
                    IngredientLine(
                        original_text="1 tsp baking powder [crossed out: or soda]",
                        item="baking powder [crossed out: or soda]",
                        quantity="1",
                        unit="tsp",
                        source_face=0,
                    ),
                ],
                steps=[
                    Step(original_text="[crossed out: Chill overnight.]", text="[crossed out: Chill overnight.]", source_face=0),
                    Step(
                        original_text="Bake at [crossed out: 350] 375 degrees.",
                        text="Bake at [crossed out: 350] 375 degrees.",
                        source_face=0,
                    ),
                ],
            )
        ],
    )
    transcript = Transcript(
        faces=[FaceTranscript(face_index=0, text="1 egg\n[crossed out: 1/4 soda]\n1 tsp baking powder", confidence=0.95)],
        model="gemini-4-hydrogen",
        prompt_id="transcribe_handwritten_v1",
        prompt_version="v1",
    )

    out = _postprocess_recipe(recipe, transcript, n_faces=1)
    ings = out.sections[0].ingredients
    steps = out.sections[0].steps

    assert [i.item for i in ings] == ["egg", "baking powder"]
    assert ings[1].original_text == "1 tsp baking powder"
    assert len(steps) == 1
    assert steps[0].original_text == "Bake at 375 degrees."
    assert steps[0].text == "Bake at 375 degrees."


def test_multi_recipe_page_starting_with_continuation_remains_candidate_anchor() -> None:
    spread_fp = VisualFingerprint(
        card_id="spread_p10_11.jpg",
        image_path="/memory/spread_p10_11.jpg",
        sha256_hash="a" * 64,
        role=CardRole.SEQUENCE_CONTINUATION,
        visible_title="Soup (continued)",
        looks_like_back=False,
        contains_multiple_recipes=True,
        recipe_count_estimate=7,
    )
    single_cont_fp = VisualFingerprint(
        card_id="back_card.jpg",
        image_path="/memory/back_card.jpg",
        sha256_hash="b" * 64,
        role=CardRole.SEQUENCE_CONTINUATION,
        visible_title="Soup (continued)",
        looks_like_back=True,
        contains_multiple_recipes=False,
    )
    rejected_multi_fp = VisualFingerprint(
        card_id="ad_sheet.jpg",
        image_path="/memory/ad_sheet.jpg",
        sha256_hash="c" * 64,
        role=CardRole.UNKNOWN,
        content_category="advertisement",
        non_recipe_confidence=0.95,
        contains_multiple_recipes=True,
    )

    assert _is_candidate_anchor(spread_fp) is True
    assert _is_candidate_anchor(single_cont_fp) is False
    assert _is_candidate_anchor(rejected_multi_fp) is False


def test_evaluator_excludes_multi_recipe_page_excluded_gold_from_unmatched_and_ece() -> None:
    gt = {
        "tier": "T3",
        "decks": [
            {
                "deck_id": "d01",
                "deck_type": "real_modern",
                "images": [{"image_id": "page1.jpg", "modality": "HANDWRITTEN"}],
                "non_recipe_images": [],
                "recipes": [
                    {
                        "recipe_id": "r001",
                        "faces": ["page1.jpg"],
                        "structured": {
                            "title": "Carrot Ring",
                            "ingredients": [{"raw": "2 cups carrots", "quantity": "2", "unit": "cups", "item": "carrots"}],
                            "directions": ["Bake 40 minutes."],
                        },
                        "verbatim": ["Carrot Ring\n2 cups carrots\nBake 40 minutes."],
                        "structured_status": "verified",
                    },
                    {
                        "recipe_id": "r002",
                        "faces": ["page1.jpg"],
                        "excluded_reason": "memorization_probe_match (overlap: 0.67)",
                        "structured": {
                            "title": "Butterscotch Pie",
                            "ingredients": [{"raw": "1 pint milk", "quantity": "1", "unit": "pint", "item": "milk"}],
                            "directions": ["Cook in double boiler until thick."],
                        },
                        "verbatim": ["Butterscotch Pie\n1 pint milk\nCook in double boiler until thick."],
                        "structured_status": "drafted_unreviewed",
                    },
                ],
            }
        ],
    }
    outputs = {
        "run_id": "test_run",
        "tier": "T3",
        "status": "ok",
        "decks": [
            {
                "deck_id": "d01",
                "status": "ok",
                "recipes": [
                    {
                        "pred_id": "p1",
                        "image_ids": ["page1.jpg"],
                        "confidence": 0.92,
                        "recipe": {
                            "title": "Carrot Ring",
                            "ingredients": ["2 cups carrots"],
                            "directions": ["Bake 40 minutes."],
                        },
                    },
                    {
                        "pred_id": "p2",
                        "image_ids": ["page1.jpg"],
                        "confidence": 0.88,
                        "recipe": {
                            "title": "Butterscotch Pie",
                            "ingredients": ["1 pint milk"],
                            "directions": ["Cook in double boiler until thick."],
                        },
                    },
                    {
                        "pred_id": "p3",
                        "image_ids": ["page1.jpg"],
                        "confidence": 0.50,
                        "recipe": {
                            "title": "Hallucinated Soup",
                            "ingredients": ["1 cup mystery broth"],
                            "directions": ["Boil rapidly."],
                        },
                    },
                ],
                "unassigned_image_ids": [],
                "failures": [],
            }
        ],
    }

    report = score_evaluation(outputs_data=outputs, gt_data=gt)
    deck = report["decks"][0]
    assert deck["extraction"]["n_matched"] == 1
    assert deck["extraction"]["n_excluded_pred"] == 1
    assert deck["extraction"]["n_unmatched_pred"] == 1  # only Hallucinated Soup remains unmatched
    assert deck["calibration"]["n_pred"] == 2  # Carrot Ring + Hallucinated Soup (Butterscotch Pie excluded)
    assert deck["calibration"]["n_with_confidence"] == 2
