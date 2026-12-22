"""Offline tests for Phase 4 Bucket C Track 3:
Multi-recipe page continuation chaining & 3+ page spread auto-split.

Covers:
1. content.py: starts_with_incoming_continuation & _compute_title_position
2. linkmodel.py: _titles_conflict
3. optimizer.py: _titles_conflict, c_no_pred start-prior gating, path_cover, PairingOptimizer
4. orchestrator.py: _looks_like_incoming_continuation, top-strip continuation synthesis,
   and per-transition chain decomposition in build_auto_approvals.
"""

from __future__ import annotations

from typing import List, Optional

import pytest

from recipeboxer.agent.orchestrator import (
    _looks_like_incoming_continuation,
    build_auto_approvals,
)
from recipeboxer.correlation.content import (
    content_features,
    starts_with_incoming_continuation,
)
from recipeboxer.correlation.linkmodel import _titles_conflict as lm_titles_conflict
from recipeboxer.correlation.optimizer import (
    PairingOptimizer,
    _titles_conflict as opt_titles_conflict,
    path_cover,
)
from recipeboxer.models.correlation import CorrelationProposal
from recipeboxer.models.domain import (
    BoundaryText,
    CardRegion,
    CardRole,
    VisualFingerprint,
)


def _make_fp(
    card_id: str,
    *,
    role: CardRole = CardRole.SEQUENCE_START,
    visible_title: Optional[str] = None,
    visible_titles: Optional[List[str]] = None,
    first_lines: Optional[List[str]] = None,
    last_lines: Optional[List[str]] = None,
    boundary_first: str = "",
    boundary_last: str = "",
    text_cut_off_start: Optional[bool] = None,
    text_cut_off_end: Optional[bool] = None,
    contains_multiple_recipes: bool = False,
    proposed_regions: Optional[List[CardRegion]] = None,
    has_ingredients: Optional[bool] = None,
    has_directions: Optional[bool] = None,
) -> VisualFingerprint:
    return VisualFingerprint(
        card_id=card_id,
        image_path=f"/synthetic/{card_id}.jpg",
        sha256_hash=f"{card_id:0<64}"[:64].replace("_", "0"),
        role=role,
        visible_title=visible_title,
        visible_titles=visible_titles or [],
        first_lines=first_lines or [],
        last_lines=last_lines or [],
        boundary_text=BoundaryText(
            first_line=boundary_first,
            last_line=boundary_last,
            is_cut_off_mid_sentence=bool(text_cut_off_end),
        ),
        text_cut_off_start=text_cut_off_start,
        text_cut_off_end=text_cut_off_end,
        contains_multiple_recipes=contains_multiple_recipes,
        recipe_count_estimate=max(1, len(proposed_regions or []) or len(visible_titles or []) or (2 if contains_multiple_recipes else 1)),
        proposed_regions=proposed_regions or [],
        has_ingredients=has_ingredients,
        has_directions=has_directions,
    )


# ---------------------------------------------------------------------------
# 1. content.py & linkmodel.py: multi-recipe / cut-start continuation linking
# ---------------------------------------------------------------------------


def test_content_title_position_and_linkmodel_allow_cut_start_and_multipage_continuation() -> None:
    p13 = _make_fp(
        "p13",
        visible_title="Amber Pear Tart",
        last_lines=["Fold in the spiced pear slices and"],
        text_cut_off_end=True,
        has_ingredients=True,
        has_directions=True,
    )
    # Multi-recipe page with explicit text_cut_off_start=True
    p14_cut = _make_fp(
        "p14_cut",
        visible_title="Ginger Oat Bars",
        first_lines=["bake at 350 degrees until golden."],
        text_cut_off_start=True,
        contains_multiple_recipes=True,
    )
    # Multi-recipe page where text_cut_off_start is False/None, but opening line does NOT match visible_title
    p14_below_top = _make_fp(
        "p14_below_top",
        visible_title="Ginger Oat Bars",
        first_lines=["bake at 350 degrees until golden."],
        text_cut_off_start=False,
        contains_multiple_recipes=True,
    )
    # Multi-recipe page via boundary_text.first_line when first_lines is empty
    p14_boundary = _make_fp(
        "p14_boundary",
        visible_title="Ginger Oat Bars",
        boundary_first="cool completely on a wire rack.",
        contains_multiple_recipes=True,
    )
    # Multi-recipe page whose visible_title IS on the opening line (genuine new recipe at top)
    p14_title_at_top = _make_fp(
        "p14_title_at_top",
        visible_title="Ginger Oat Bars",
        first_lines=["Ginger Oat Bars"],
        text_cut_off_start=False,
        contains_multiple_recipes=True,
    )
    # Standard 1-recipe page with a distinct title (genuine title clash)
    p_clash = _make_fp(
        "p_clash",
        visible_title="Ginger Oat Bars",
        first_lines=["Ginger Oat Bars"],
        text_cut_off_start=False,
        contains_multiple_recipes=False,
    )

    assert starts_with_incoming_continuation(p14_cut) is True
    assert starts_with_incoming_continuation(p14_below_top) is True
    assert starts_with_incoming_continuation(p14_boundary) is True
    assert starts_with_incoming_continuation(p14_title_at_top) is False
    assert starts_with_incoming_continuation(p_clash) is False

    for target in (p14_cut, p14_below_top, p14_boundary):
        title_ev = {f.name: f for f in content_features(p13, target)}["title_position"]
        assert title_ev.raw == pytest.approx(0.85)
        assert lm_titles_conflict(p13, target) == 0.0

    # Genuine conflicts must still be penalized / flagged
    for target in (p14_title_at_top, p_clash):
        title_ev = {f.name: f for f in content_features(p13, target)}["title_position"]
        assert title_ev.raw == 0.0
        assert lm_titles_conflict(p13, target) == 1.0

    # Untitled predecessor -> cut-start multi-recipe page also scores 0.85 (not 0.0 reverse order)
    p_untitled = _make_fp("p_untitled", visible_title=None, text_cut_off_end=True)
    ev_untitled = {f.name: f for f in content_features(p_untitled, p14_cut)}["title_position"]
    assert ev_untitled.raw == pytest.approx(0.85)


# ---------------------------------------------------------------------------
# 2. optimizer.py: _titles_conflict, c_no_pred gating, and path_cover
# ---------------------------------------------------------------------------


def test_optimizer_path_cover_links_2_and_3_page_multipage_chains_and_splits_true_clashes() -> None:
    node_costs = {
        "p13": {
            "expects_continuation": 0.90,
            "is_complete": 0.15,
            "is_start": 0.85,
            "has_title": True,
            "visible_title": "Amber Pear Tart",
            "text_cut_off_start": False,
            "contains_multiple_recipes": False,
            "title_at_top": True,
        },
        "p14": {
            "expects_continuation": 0.85,
            "is_complete": 0.20,
            "is_start": 0.30,
            "has_title": True,
            "visible_title": "Ginger Oat Bars",
            "text_cut_off_start": True,
            "contains_multiple_recipes": True,
            "title_at_top": False,
        },
        "p15": {
            "expects_continuation": 0.20,
            "is_complete": 0.70,
            "is_start": 0.30,
            "has_title": True,
            "visible_title": "Maple Squash Soup",
            "text_cut_off_start": False,
            "contains_multiple_recipes": True,
            "title_at_top": False,
        },
        "p16_clash": {
            "expects_continuation": 0.20,
            "is_complete": 0.90,
            "is_start": 0.90,
            "has_title": True,
            "visible_title": "Cardamom Plum Loaf",
            "text_cut_off_start": False,
            "contains_multiple_recipes": False,
            "title_at_top": True,
        },
        "p17_multi_top": {
            "expects_continuation": 0.20,
            "is_complete": 0.90,
            "is_start": 0.90,
            "has_title": True,
            "visible_title": "Spiced Fig Jam",
            "text_cut_off_start": False,
            "contains_multiple_recipes": True,
            "title_at_top": True,
        },
    }

    # Direct conflict checks matching Track 2 contract keys
    assert opt_titles_conflict("p13", "p14", node_costs) is False
    assert opt_titles_conflict("p14", "p15", node_costs) is False
    assert opt_titles_conflict("p13", "p15", node_costs) is False
    assert opt_titles_conflict("p13", "p16_clash", node_costs) is True
    assert opt_titles_conflict("p15", "p16_clash", node_costs) is True
    assert opt_titles_conflict("p13", "p17_multi_top", node_costs) is True

    # 2-page link [p13, p14] succeeds
    chains_2 = path_cover(["p13", "p14"], {("p13", "p14"): 0.85}, node_costs)
    assert chains_2 == [["p13", "p14"]]

    # 3-page chain [p13, p14, p15] stays intact while p16_clash and p17_multi_top stay split
    links_full = {
        ("p13", "p14"): 0.85,
        ("p14", "p15"): 0.82,
        ("p15", "p16_clash"): 0.90,
        ("p16_clash", "p17_multi_top"): 0.90,
    }
    chains_full = path_cover(
        ["p13", "p14", "p15", "p16_clash", "p17_multi_top"],
        links_full,
        node_costs,
    )
    assert ["p13", "p14", "p15"] in chains_full
    assert ["p16_clash"] in chains_full
    assert ["p17_multi_top"] in chains_full


def test_optimizer_c_no_pred_does_not_penalize_mid_recipe_multi_recipe_page() -> None:
    """When a titled multi-recipe page starts mid-recipe, path_cover must not force is_st >= 0.90."""
    # Borderline probability p=0.44:
    # With c_no_succ(a)=0.45 and c_no_pred(b)=0.52 (is_start=0.20, NOT forced to 0.90),
    # total dummy cost ~ 0.97 > -ln(0.44) ~ 0.82 -> linked!
    # If is_st were forced to 0.90, c_no_pred(b)=0.18 -> total dummy cost ~ 0.63 < 0.82 -> split!
    links = {("p13", "p14"): 0.44}
    node_costs_mid = {
        "p13": {"expects_continuation": 0.68, "is_complete": 0.50, "is_start": 0.85, "has_title": True, "visible_title": "Amber Pear Tart"},
        "p14": {
            "expects_continuation": 0.30,
            "is_complete": 0.50,
            "is_start": 0.20,
            "has_title": True,
            "visible_title": "Ginger Oat Bars",
            "text_cut_off_start": True,
            "contains_multiple_recipes": True,
            "title_at_top": False,
        },
    }
    assert path_cover(["p13", "p14"], links, node_costs_mid) == [["p13", "p14"]]

    # Same title (no conflict), but normal top-of-page title start -> is_st forced to 0.90 -> stays split
    node_costs_top = {
        "p13": dict(node_costs_mid["p13"]),
        "p14": {
            "expects_continuation": 0.30,
            "is_complete": 0.50,
            "is_start": 0.20,
            "has_title": True,
            "visible_title": "Amber Pear Tart",
            "text_cut_off_start": False,
            "contains_multiple_recipes": False,
            "title_at_top": True,
        },
    }
    assert path_cover(["p13", "p14"], links, node_costs_top) == [["p13"], ["p14"]]


def test_pairing_optimizer_populates_continuation_node_cost_keys() -> None:
    p13 = _make_fp("p13", visible_title="Amber Pear Tart", text_cut_off_end=True)
    p14 = _make_fp(
        "p14",
        visible_title="Ginger Oat Bars",
        first_lines=["serve warm with whipped cream."],
        text_cut_off_start=True,
        text_cut_off_end=True,
        contains_multiple_recipes=True,
    )
    p15 = _make_fp(
        "p15",
        visible_title="Maple Squash Soup",
        first_lines=["cut into squares once cool."],
        text_cut_off_start=False,
        contains_multiple_recipes=True,
    )
    proposals = [
        CorrelationProposal(
            proposal_id="e1",
            ordered_card_ids=["p13", "p14"],
            heuristic_score=0.88,
            semantic_score=0.90,
            confidence=0.90,
            recommended_action="PAIR",
        ),
        CorrelationProposal(
            proposal_id="e2",
            ordered_card_ids=["p14", "p15"],
            heuristic_score=0.86,
            semantic_score=0.88,
            confidence=0.88,
            recommended_action="PAIR",
        ),
    ]
    res = PairingOptimizer().optimize_proposals([p13, p14, p15], proposals)
    assert [p.ordered_card_ids for p in res.proposals] == [["p13", "p14", "p15"]]


# ---------------------------------------------------------------------------
# 3. orchestrator.py: 3+ page spread decomposition & top-strip synthesis
# ---------------------------------------------------------------------------


def test_build_auto_approvals_3page_spread_with_explicit_leading_continuations() -> None:
    p13 = _make_fp(
        "p13",
        visible_title="Amber Pear Tart",
        text_cut_off_end=True,
        contains_multiple_recipes=False,
    )
    p14 = _make_fp(
        "p14",
        role=CardRole.STANDALONE,
        visible_title="Ginger Oat Bars",
        visible_titles=["Ginger Oat Bars", "Maple Squash Soup"],
        text_cut_off_start=True,
        text_cut_off_end=True,
        contains_multiple_recipes=True,
        proposed_regions=[
            CardRegion(region_id="p14_r0", parent_card_id="p14", bbox=(0.0, 0.0, 0.18, 1.0), label=""),
            CardRegion(region_id="p14_r1", parent_card_id="p14", bbox=(0.18, 0.0, 0.62, 1.0), label="Ginger Oat Bars"),
            CardRegion(region_id="p14_r2", parent_card_id="p14", bbox=(0.62, 0.0, 1.0, 1.0), label="Maple Squash Soup"),
        ],
    )
    p15 = _make_fp(
        "p15",
        role=CardRole.STANDALONE,
        visible_title="Cardamom Plum Loaf",
        visible_titles=["Cardamom Plum Loaf"],
        text_cut_off_start=True,
        contains_multiple_recipes=True,
        proposed_regions=[
            CardRegion(region_id="p15_r0", parent_card_id="p15", bbox=(0.0, 0.0, 0.25, 1.0), label="Maple Squash Soup (cont.)"),
            CardRegion(region_id="p15_r1", parent_card_id="p15", bbox=(0.25, 0.0, 1.0, 1.0), label="Cardamom Plum Loaf"),
        ],
    )

    prop = CorrelationProposal(
        proposal_id="p_3page",
        ordered_card_ids=["p13", "p14", "p15"],
        recommended_action="SEQUENCE",
    )
    approvals, skipped = build_auto_approvals([prop], {"p13": p13, "p14": p14, "p15": p15})

    assert skipped == []
    assert len(approvals) == 4

    # Transition 1: [p13, p14] scoped to p14_r0
    assert approvals[0].ordered_card_ids == ["p13", "p14"]
    assert [(r.parent_card_id, r.region_id) for r in approvals[0].regions] == [("p14", "p14_r0")]

    # Transition 2: [p14, p15] scoped to [p14_r2, p15_r0]
    assert approvals[1].ordered_card_ids == ["p14", "p15"]
    assert [(r.parent_card_id, r.region_id) for r in approvals[1].regions] == [
        ("p14", "p14_r2"),
        ("p15", "p15_r0"),
    ]

    # Standalone unconsumed regions: p14_r1 ("Ginger Oat Bars") and p15_r1 ("Cardamom Plum Loaf")
    standalones = [(a.ordered_card_ids, a.regions[0].region_id, a.regions[0].label) for a in approvals[2:]]
    assert standalones == [
        (["p14"], "p14_r1", "Ginger Oat Bars"),
        (["p15"], "p15_r1", "Cardamom Plum Loaf"),
    ]


def test_build_auto_approvals_3page_spread_synthesizes_missing_top_continuation_preserving_regs0() -> None:
    p13 = _make_fp(
        "p13",
        visible_title="Amber Pear Tart",
        text_cut_off_end=True,
        contains_multiple_recipes=False,
    )
    # Gemini omitted the top continuation region (0.0..0.14); regs[0] starts at ymin=0.14 for a titled recipe!
    p14_r0 = CardRegion(region_id="p14_bars", parent_card_id="p14", bbox=(0.14, 0.0, 0.58, 1.0), label="Ginger Oat Bars")
    p14_r1 = CardRegion(region_id="p14_soup", parent_card_id="p14", bbox=(0.58, 0.0, 1.0, 1.0), label="Maple Squash Soup")
    p14 = _make_fp(
        "p14",
        role=CardRole.STANDALONE,
        visible_title="Ginger Oat Bars",
        visible_titles=["Ginger Oat Bars", "Maple Squash Soup"],
        text_cut_off_start=True,
        text_cut_off_end=True,
        contains_multiple_recipes=True,
        proposed_regions=[p14_r0, p14_r1],
    )
    # p15 ALSO omitted its top continuation region (starts at ymin=0.18)
    p15_r0 = CardRegion(region_id="p15_loaf", parent_card_id="p15", bbox=(0.18, 0.0, 0.60, 1.0), label="Cardamom Plum Loaf")
    p15_r1 = CardRegion(region_id="p15_jam", parent_card_id="p15", bbox=(0.60, 0.0, 1.0, 1.0), label="Spiced Fig Jam")
    p15 = _make_fp(
        "p15",
        role=CardRole.STANDALONE,
        visible_title="Cardamom Plum Loaf",
        visible_titles=["Cardamom Plum Loaf", "Spiced Fig Jam"],
        text_cut_off_start=True,
        contains_multiple_recipes=True,
        proposed_regions=[p15_r0, p15_r1],
    )

    # Confirm _looks_like_incoming_continuation rejects titled regs[0] starting at ymin >= 0.08
    assert _looks_like_incoming_continuation(p14_r0, p14, None, prev_title="Amber Pear Tart") is False
    assert _looks_like_incoming_continuation(p15_r0, p15, p14_r1, prev_title="Maple Squash Soup") is False

    prop = CorrelationProposal(
        proposal_id="p_synth",
        ordered_card_ids=["p13", "p14", "p15"],
        recommended_action="SEQUENCE",
    )
    approvals, skipped = build_auto_approvals([prop], {"p13": p13, "p14": p14, "p15": p15})

    assert skipped == []
    assert len(approvals) == 5

    # Transition 1: [p13, p14] gets synthesized top strip [0.0..0.15] labeled "Amber Pear Tart"
    assert approvals[0].ordered_card_ids == ["p13", "p14"]
    assert len(approvals[0].regions) == 1
    synth_14 = approvals[0].regions[0]
    assert synth_14.region_id == "p14_top_cont"
    assert synth_14.parent_card_id == "p14"
    assert synth_14.bbox == pytest.approx((0.0, 0.0, 0.15, 1.0))
    assert synth_14.label == "Amber Pear Tart"

    # Transition 2: [p14, p15] pairs p14_soup with synthesized top strip on p15 [0.0..0.19] labeled "Maple Squash Soup"
    assert approvals[1].ordered_card_ids == ["p14", "p15"]
    assert len(approvals[1].regions) == 2
    assert approvals[1].regions[0].region_id == "p14_soup"
    synth_15 = approvals[1].regions[1]
    assert synth_15.region_id == "p15_top_cont"
    assert synth_15.parent_card_id == "p15"
    assert synth_15.bbox == pytest.approx((0.0, 0.0, 0.19, 1.0))
    assert synth_15.label == "Maple Squash Soup"

    # All unconsumed standalone recipes are preserved (including regs[0] on both p14 and p15!)
    standalones = [(a.ordered_card_ids, a.regions[0].region_id, a.regions[0].label) for a in approvals[2:]]
    assert standalones == [
        (["p14"], "p14_bars", "Ginger Oat Bars"),
        (["p15"], "p15_loaf", "Cardamom Plum Loaf"),
        (["p15"], "p15_jam", "Spiced Fig Jam"),
    ]


def test_build_auto_approvals_2card_spread_and_normal_single_pair_regression() -> None:
    # 1. [multi_p14, multi_p15] 2-card spread preserves Bucket A behavior
    p14 = _make_fp(
        "p14",
        role=CardRole.STANDALONE,
        visible_titles=["Herb Scones", "Maple Squash Soup"],
        contains_multiple_recipes=True,
        proposed_regions=[
            CardRegion(region_id="r1", parent_card_id="p14", bbox=(0.0, 0.0, 0.5, 1.0), label="Herb Scones"),
            CardRegion(region_id="r2", parent_card_id="p14", bbox=(0.5, 0.0, 1.0, 1.0), label="Maple Squash Soup"),
        ],
    )
    p15 = _make_fp(
        "p15",
        role=CardRole.STANDALONE,
        visible_titles=["Cardamom Plum Loaf", "Spiced Fig Jam"],
        text_cut_off_start=True,
        contains_multiple_recipes=True,
        proposed_regions=[
            CardRegion(region_id="r_top", parent_card_id="p15", bbox=(0.0, 0.0, 0.22, 1.0), label=""),
            CardRegion(region_id="r3", parent_card_id="p15", bbox=(0.22, 0.0, 0.62, 1.0), label="Cardamom Plum Loaf"),
            CardRegion(region_id="r4", parent_card_id="p15", bbox=(0.62, 0.0, 1.0, 1.0), label="Spiced Fig Jam"),
        ],
    )
    prop_2multi = CorrelationProposal(
        proposal_id="p_2multi",
        ordered_card_ids=["p14", "p15"],
        recommended_action="PAIR",
    )
    approvals_2m, skipped_2m = build_auto_approvals([prop_2multi], {"p14": p14, "p15": p15})
    assert skipped_2m == []
    assert len(approvals_2m) == 4
    assert approvals_2m[0].proposal_id == "p_2multi"
    assert approvals_2m[0].ordered_card_ids == ["p14", "p15"]
    assert [(r.parent_card_id, r.region_id) for r in approvals_2m[0].regions] == [
        ("p14", "r2"),
        ("p15", "r_top"),
    ]
    assert [(a.ordered_card_ids, a.regions[0].label) for a in approvals_2m[1:]] == [
        (["p14"], "Herb Scones"),
        (["p15"], "Cardamom Plum Loaf"),
        (["p15"], "Spiced Fig Jam"),
    ]

    # 2. [multi_p14, single_p15] 2-card mixed spread
    single_back = _make_fp("back_only", role=CardRole.SEQUENCE_CONTINUATION, text_cut_off_start=True)
    prop_ms = CorrelationProposal(
        proposal_id="p_ms",
        ordered_card_ids=["p14", "back_only"],
        recommended_action="PAIR",
    )
    approvals_ms, _ = build_auto_approvals([prop_ms], {"p14": p14, "back_only": single_back})
    assert len(approvals_ms) == 2
    assert approvals_ms[0].ordered_card_ids == ["p14", "back_only"]
    assert [r.region_id for r in approvals_ms[0].regions] == ["r2"]
    assert approvals_ms[1].ordered_card_ids == ["p14"]
    assert [r.region_id for r in approvals_ms[1].regions] == ["r1"]

    # 3. [single_a, single_b] normal 2-card recipe unchanged
    single_a = _make_fp("single_a", visible_title="Amber Pear Tart", text_cut_off_end=True)
    single_b = _make_fp("single_b", role=CardRole.SEQUENCE_CONTINUATION, text_cut_off_start=True)
    prop_ss = CorrelationProposal(
        proposal_id="p_ss",
        ordered_card_ids=["single_a", "single_b"],
        recommended_action="PAIR",
    )
    approvals_ss, skipped_ss = build_auto_approvals([prop_ss], {"single_a": single_a, "single_b": single_b})
    assert skipped_ss == []
    assert len(approvals_ss) == 1
    assert approvals_ss[0].proposal_id == "p_ss"
    assert approvals_ss[0].ordered_card_ids == ["single_a", "single_b"]
    assert approvals_ss[0].regions == []
