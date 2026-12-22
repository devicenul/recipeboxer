"""Offline tests for Phase 4 Bucket C Track 2: Guards, OOD Confirmed-Link Floor,
Singleton Stub Rejection, node_costs Continuation Metadata, Multimodal Escalation & Prompts.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence
from unittest.mock import patch

import numpy as np
import pytest

from recipeboxer.ai.client import ImagePart, LLMRequest, LLMResponse, TextPart, UsageTokens
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.config import Settings
from recipeboxer.correlation import guards as G
from recipeboxer.correlation.engine import GroupingEngine, _title_appears_at_top
from recipeboxer.correlation.linkmodel import (
    LINK_FEATURES,
    MULTI_FEATURES,
    RANK_FEATURES,
    SINGLE_FEATURES,
    LogisticModel,
    Up3Models,
    card_descriptor,
)
from recipeboxer.correlation.semantic import (
    SetVerificationResponse,
    SetVerifier,
    _can_use_text_first,
)
from recipeboxer.models.correlation import SetVerification
from recipeboxer.models.domain import BoundaryText, CardRole, VisualFingerprint
from recipeboxer.prompts import clear_prompt_cache, get_prompt

DUMMY_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n"
    b"\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d"
    b"\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b"
    b"\x08\x00\x01\x00\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05"
    b"\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03"
    b"\x04\x05\x06\x07\x08\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xbf"
    b"\x00\xff\xd9"
)


class _MemImages:
    def __init__(self, data: Optional[Dict[str, bytes]] = None) -> None:
        self._data = dict(data or {})

    def get(self, card_id: str) -> bytes:
        return self._data.get(card_id, b"")


def _fp(
    cid: str,
    role: CardRole = CardRole.STANDALONE,
    title: Optional[str] = None,
    **kw: Any,
) -> VisualFingerprint:
    return VisualFingerprint(
        card_id=cid,
        image_path=f"/synthetic/{cid}.jpg",
        sha256_hash=cid.ljust(64, "0")[:64],
        role=role,
        visible_title=title,
        **kw,
    )


def _support_from(fps: Sequence[VisualFingerprint]) -> Dict[str, Any]:
    return G.DomainSupport.fit(fps, [card_descriptor(f) for f in fps]).to_dict()


def _in_support_card_deck() -> List[VisualFingerprint]:
    return [
        _fp(
            "ref1",
            CardRole.SEQUENCE_START,
            "Turnip Souffle",
            has_ingredients=True,
            has_directions=False,
            text_cut_off_end=True,
            first_lines=["Turnip Souffle"],
            last_lines=["2 cups mashed turnips"],
        ),
        _fp(
            "ref2",
            CardRole.SEQUENCE_CONTINUATION,
            None,
            has_ingredients=False,
            has_directions=True,
            first_lines=["Fold in egg whites"],
            last_lines=["Bake 40 minutes"],
        ),
        _fp(
            "ref3",
            CardRole.STANDALONE,
            "Quince Tart",
            has_ingredients=True,
            has_directions=True,
            first_lines=["Quince Tart"],
            last_lines=["Serve chilled"],
        ),
    ]


def _dense_page(cid: str, **kw: Any) -> VisualFingerprint:
    long_line = "take a pound of fine flour and a pound of butter beaten well together with rosewater"
    return _fp(cid, first_lines=[long_line], last_lines=[long_line], **kw)


def _ood_rank_veto_models(
    support: Dict[str, Any],
    *,
    rank_intercept: float = -6.0,
    include_link_ood: bool = False,
) -> Up3Models:
    """Models where rank_logit is strongly negative (-6.0) so CardForge link_m vetoes unless floored to -2.5.

    link_m logit = intercept(-1.0) + 1.0 * eff_rl + 5.0 * sv_pos_direct:
      - without floor (eff_rl = -6.0): logit = -2.0 -> p = 0.119 (unlinked)
      - with floor    (eff_rl = -2.5): logit = +1.5 -> p = 0.818 (linked)
    """
    rank = LogisticModel(RANK_FEATURES, coef=np.zeros(len(RANK_FEATURES)), intercept=rank_intercept)
    link = LogisticModel(LINK_FEATURES, coef=np.zeros(len(LINK_FEATURES)), intercept=-1.0)
    link.coef[LINK_FEATURES.index("rank_logit")] = 1.0
    link.coef[LINK_FEATURES.index("sv_pos_direct")] = 5.0
    const = lambda names: LogisticModel(names, coef=np.zeros(len(names)), intercept=1.0)  # noqa: E731
    bundle: Dict[str, Any] = {
        "pre": rank,
        "rank": rank,
        "link": link,
        "single": const(SINGLE_FEATURES),
        "multi": const(MULTI_FEATURES),
    }
    if include_link_ood:
        # Strict OOD model that keeps p low at rank_logit=-6.0 to prove floor is skipped when link_ood exists
        link_ood = LogisticModel(LINK_FEATURES, coef=np.zeros(len(LINK_FEATURES)), intercept=-1.0)
        link_ood.coef[LINK_FEATURES.index("rank_logit")] = 1.0
        link_ood.coef[LINK_FEATURES.index("sv_pos_direct")] = 5.0
        bundle["link_ood"] = link_ood
    return Up3Models(bundle, meta={"support": support})


class _StubVerifier:
    def __init__(
        self,
        cont: Dict[str, List[str]],
        *,
        verified_quotes: Optional[Dict[str, List[str]]] = None,
        unverified_quotes: Optional[Dict[str, List[str]]] = None,
        conf: float = 0.92,
    ) -> None:
        self.cont = cont
        self.verified_quotes = verified_quotes or {}
        self.unverified_quotes = unverified_quotes or {}
        self.conf = conf

    async def verify(self, anchor, candidates, images=None):
        cids = [c.card_id for c in candidates]
        conts = [c for c in self.cont.get(anchor.card_id, []) if c in cids]
        vq = list(self.verified_quotes.get(anchor.card_id, []))
        uq = list(self.unverified_quotes.get(anchor.card_id, []))
        return SetVerification(
            anchor=anchor.card_id,
            continuations=conts,
            rejected=[c for c in cids if c not in conts],
            confidence=self.conf,
            evidence_quotes=vq + uq,
            verified_quotes=vq,
            unverified_quotes=uq,
            model="stub",
            prompt_id="set_verify_v1",
            prompt_version="v1",
        )


class _BatchStubClient:
    def __init__(self, responses: List[SetVerificationResponse]) -> None:
        self.use_batch_api = True
        self._responses = list(responses)
        self.batch_calls: List[List[LLMRequest]] = []

    async def generate_batch(self, reqs: Sequence[LLMRequest]) -> List[LLMResponse]:
        self.batch_calls.append(list(reqs))
        out: List[LLMResponse] = []
        for req in reqs:
            resp_obj = self._responses.pop(0)
            out.append(
                LLMResponse(
                    parsed=resp_obj,
                    raw_text=resp_obj.model_dump_json(),
                    model=req.model,
                    usage=UsageTokens(),
                )
            )
        return out


# ---------------------------------------------------------------------------
# 1. is_nonrecipe back-of-card cooking note exemption
# ---------------------------------------------------------------------------


def test_is_nonrecipe_exempts_back_of_card_notes_and_continuations() -> None:
    back_note = _fp(
        "back_note",
        CardRole.UNKNOWN,
        None,
        looks_like_back=True,
        has_ingredients=False,
        has_directions=False,
        first_lines=["Serve warm with spiced cream"],
        last_lines=["Serve warm with spiced cream"],
    )
    cont_cat = _fp(
        "cont_cat",
        CardRole.UNKNOWN,
        None,
        looks_like_back=False,
        content_category="continuation_or_note",
        has_ingredients=False,
        has_directions=False,
        first_lines=["Keep chilled until ready"],
    )
    cont_role = _fp(
        "cont_role",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        looks_like_back=False,
        has_ingredients=False,
        has_directions=False,
        first_lines=["Double for holiday pan"],
    )
    assert G.is_nonrecipe(card_descriptor(back_note), back_note) is False
    assert G.is_nonrecipe(card_descriptor(cont_cat), cont_cat) is False
    assert G.is_nonrecipe(card_descriptor(cont_role), cont_role) is False


def test_is_nonrecipe_still_flags_bare_dish_list_stubs_and_distractors() -> None:
    bare_stub = _fp(
        "stub_1",
        CardRole.UNKNOWN,
        "Holiday Baking",
        looks_like_back=False,
        content_category="recipe",
        has_ingredients=False,
        has_directions=False,
        first_lines=["Holiday Baking", "Shortbread, Ginger Snaps"],
        last_lines=["Shortbread, Ginger Snaps"],
    )
    personal_stub = _fp(
        "stub_2",
        CardRole.STANDALONE,
        "Grocery List",
        looks_like_back=False,
        content_category="personal_non_recipe",
        has_ingredients=False,
        has_directions=False,
        first_lines=["Milk, Eggs, Butter"],
    )
    assert G.is_nonrecipe(card_descriptor(bare_stub), bare_stub) is True
    assert G.is_nonrecipe(card_descriptor(personal_stub), personal_stub) is True


# ---------------------------------------------------------------------------
# 2. OOD confirmed-link floor in strict_mode with link_ood=None
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_strict_mode_ood_confirmed_link_floor_links_strong_1to1_and_blocks_unconfirmed() -> None:
    sup = _support_from(_in_support_card_deck() * 4)
    pages = [
        _dense_page(
            "p1",
            role=CardRole.SEQUENCE_START,
            title="To make a Plum Tart",
            has_ingredients=False,
            has_directions=True,
            text_cut_off_end=True,
        ),
        _dense_page(
            "p2",
            role=CardRole.SEQUENCE_CONTINUATION,
            has_ingredients=False,
            has_directions=True,
            text_cut_off_start=True,
        ),
        _dense_page("p3", title="To make Rose Syrup", has_ingredients=False, has_directions=True),
        _dense_page("p4", title="To make Oat Cakes", has_ingredients=False, has_directions=True),
    ]

    # Case A: Strong, quote-verified, 1-to-1 confirmation in strict_mode with link_ood=None
    # overcomes strongly negative CardForge rank_logit (-6.0) via eff_rl floor (-2.5).
    eng_ok = GroupingEngine(
        set_verifier=_StubVerifier({"p1": ["p2"]}, verified_quotes={"p1": ["rosewater"]}, conf=0.88),
        models=_ood_rank_veto_models(sup, rank_intercept=-6.0, include_link_ood=False),
    )
    eng_ok.MIN_CARDS_FITTED = 0
    res_ok = await eng_ok.group(pages, _MemImages(), settings=Settings(gemini_api_key=None))
    assert res_ok.stats["domain_guard"]["strict_mode"] is True
    assert ["p1", "p2"] in res_ok.chains

    # Case B: Unverified/contradicted quote (uq > 0) MUST STILL be blocked in strict_mode.
    eng_uq = GroupingEngine(
        set_verifier=_StubVerifier(
            {"p1": ["p2"]},
            verified_quotes={"p1": ["rosewater"]},
            unverified_quotes={"p1": ["hallucinated line"]},
            conf=0.95,
        ),
        models=_ood_rank_veto_models(sup, rank_intercept=-6.0, include_link_ood=False),
    )
    eng_uq.MIN_CARDS_FITTED = 0
    res_uq = await eng_uq.group(pages, _MemImages(), settings=Settings(gemini_api_key=None))
    assert res_uq.stats["domain_guard"]["strict_mode"] is True
    assert ["p1", "p2"] not in res_uq.chains
    assert res_uq.stats["link_gates"].get("strict_unconfirmed", 0) >= 1

    # Case C: Low confidence (< 0.60) MUST STILL be blocked in strict_mode.
    eng_low = GroupingEngine(
        set_verifier=_StubVerifier({"p1": ["p2"]}, verified_quotes={"p1": ["rosewater"]}, conf=0.55),
        models=_ood_rank_veto_models(sup, rank_intercept=-6.0, include_link_ood=False),
    )
    eng_low.MIN_CARDS_FITTED = 0
    res_low = await eng_low.group(pages, _MemImages(), settings=Settings(gemini_api_key=None))
    assert ["p1", "p2"] not in res_low.chains
    assert res_low.stats["link_gates"].get("strict_unconfirmed", 0) >= 1

    # Case D: Moderate confidence (0.70, passes 0.60 gate but below 0.80 strong threshold)
    # does NOT get the OOD floor, so strongly negative rank_logit keeps it unlinked.
    eng_mid = GroupingEngine(
        set_verifier=_StubVerifier({"p1": ["p2"]}, verified_quotes={"p1": ["rosewater"]}, conf=0.70),
        models=_ood_rank_veto_models(sup, rank_intercept=-6.0, include_link_ood=False),
    )
    eng_mid.MIN_CARDS_FITTED = 0
    res_mid = await eng_mid.group(pages, _MemImages(), settings=Settings(gemini_api_key=None))
    assert ["p1", "p2"] not in res_mid.chains

    # Case E: When link_ood IS shipped, the fallback floor is not applied.
    eng_shipped = GroupingEngine(
        set_verifier=_StubVerifier({"p1": ["p2"]}, verified_quotes={"p1": ["rosewater"]}, conf=0.92),
        models=_ood_rank_veto_models(sup, rank_intercept=-6.0, include_link_ood=True),
    )
    eng_shipped.MIN_CARDS_FITTED = 0
    res_shipped = await eng_shipped.group(pages, _MemImages(), settings=Settings(gemini_api_key=None))
    assert ["p1", "p2"] not in res_shipped.chains


# ---------------------------------------------------------------------------
# 3. Unlinked singleton stub rejection vs paired title-only front preservation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_engine_rejects_unlinked_bare_stub_and_preserves_paired_title_front() -> None:
    title_front = _fp(
        "front_title_only",
        CardRole.SEQUENCE_START,
        "Cardamom Shortbread",
        has_ingredients=False,
        has_directions=False,
        looks_like_back=False,
        first_lines=["Cardamom Shortbread"],
        last_lines=["(over)"],
        printed_markers=["over"],
    )
    back_note = _fp(
        "back_cooking_note",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        has_ingredients=False,
        has_directions=False,
        looks_like_back=True,
        content_category="continuation_or_note",
        first_lines=["Bake at 325F until pale gold"],
        last_lines=["Bake at 325F until pale gold"],
    )
    bare_stub = _fp(
        "bare_stub",
        CardRole.STANDALONE,
        "Baking Ideas",
        has_ingredients=False,
        has_directions=False,
        looks_like_back=False,
        content_category="recipe",
        first_lines=["Baking Ideas", "Scones, Biscuits"],
        last_lines=["Scones, Biscuits"],
    )
    degraded_stub = _fp(
        "deg_stub",
        CardRole.UNKNOWN,
        "Blurry Note",
        has_ingredients=False,
        has_directions=False,
        looks_like_back=False,
        degraded=True,
    )
    normal_recipe = _fp(
        "normal_rec",
        CardRole.STANDALONE,
        "Beet Salad",
        has_ingredients=True,
        has_directions=True,
        first_lines=["Beet Salad"],
        last_lines=["Toss with dill"],
    )
    omitted_bools_recipe = _fp(
        "omitted_bools",
        CardRole.STANDALONE,
        "Rye Toast",
        has_ingredients=None,
        has_directions=None,
        content_category="recipe",
        first_lines=["Rye Toast"],
    )

    eng = GroupingEngine(
        set_verifier=_StubVerifier(
            {"front_title_only": ["back_cooking_note"]},
            verified_quotes={"front_title_only": ["Bake at 325F until pale gold"]},
            conf=0.92,
        ),
    )
    res = await eng.group(
        [title_front, back_note, bare_stub, degraded_stub, normal_recipe, omitted_bools_recipe],
        _MemImages(),
        settings=Settings(gemini_api_key=None),
    )

    props_by_cards = {tuple(p.ordered_card_ids): p for p in res.proposals}
    assert ("front_title_only", "back_cooking_note") in props_by_cards
    assert props_by_cards[("front_title_only", "back_cooking_note")].recommended_action == "PAIR"

    assert ("bare_stub",) in props_by_cards
    assert props_by_cards[("bare_stub",)].recommended_action == "LIKELY_REJECT"

    # Degraded singleton must never be auto-rejected
    assert ("deg_stub",) in props_by_cards
    assert props_by_cards[("deg_stub",)].recommended_action == "STANDALONE"
    assert "deg_stub" in res.needs_review

    assert ("normal_rec",) in props_by_cards
    assert props_by_cards[("normal_rec",)].recommended_action == "STANDALONE"

    # Singleton with omitted (None) has_ingredients/has_directions must NOT be flagged LIKELY_REJECT
    assert ("omitted_bools",) in props_by_cards
    assert props_by_cards[("omitted_bools",)].recommended_action == "STANDALONE"


# ---------------------------------------------------------------------------
# 4. node_costs continuation metadata & _title_appears_at_top
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title,first_lines,bt_first,expected",
    [
        ("Spiced Pear Crisp", ["Spiced Pear Crisp"], "", True),
        ("Spiced Pear Crisp", ["Bake 35 minutes until golden brown"], "", False),
        ("Spiced Pear Crisp", [], "", True),
        ("Spiced Pear Crisp", [], "Spiced Pear Crisp", True),
        ("Spiced Pear Crisp", [], "Serve warm with custard", False),
        (None, ["Anything at the top"], "", False),
        ("", [], "", False),
    ],
)
def test_title_appears_at_top_helper(
    title: Optional[str],
    first_lines: List[str],
    bt_first: str,
    expected: bool,
) -> None:
    fp = _fp(
        "c_top",
        title=title,
        first_lines=first_lines,
        boundary_text=BoundaryText(first_line=bt_first),
    )
    assert _title_appears_at_top(fp) is expected


@pytest.mark.asyncio
async def test_engine_populates_node_costs_continuation_metadata() -> None:
    page_top = _fp(
        "pg_top",
        CardRole.STANDALONE,
        "Fennel Bread",
        has_ingredients=True,
        has_directions=True,
        first_lines=["Fennel Bread"],
        text_cut_off_start=False,
        contains_multiple_recipes=False,
    )
    page_cont_multi = _fp(
        "pg_multi",
        CardRole.STANDALONE,
        "Honey Ginger Cake",
        has_ingredients=True,
        has_directions=True,
        first_lines=["and stir continuously until thickened."],
        text_cut_off_start=True,
        contains_multiple_recipes=True,
    )
    captured_costs: Dict[str, Dict[str, Any]] = {}

    from recipeboxer.correlation.optimizer import path_cover as real_path_cover

    def _spy_path_cover(nodes, links, node_costs):
        captured_costs.update(node_costs)
        return real_path_cover(nodes, links, node_costs)

    eng = GroupingEngine(set_verifier=_StubVerifier({}))
    with patch("recipeboxer.correlation.engine.path_cover", side_effect=_spy_path_cover):
        await eng.group([page_top, page_cont_multi], _MemImages(), settings=Settings(gemini_api_key=None))

    assert captured_costs["pg_top"]["text_cut_off_start"] is False
    assert captured_costs["pg_top"]["contains_multiple_recipes"] is False
    assert captured_costs["pg_top"]["title_at_top"] is True

    assert captured_costs["pg_multi"]["text_cut_off_start"] is True
    assert captured_costs["pg_multi"]["contains_multiple_recipes"] is True
    assert captured_costs["pg_multi"]["title_at_top"] is False


# ---------------------------------------------------------------------------
# 5. Multimodal escalation for terse back/notes & show-through bleed-through
# ---------------------------------------------------------------------------


def test_can_use_text_first_rejects_terse_back_and_notes() -> None:
    anchor = _fp(
        "a_front",
        CardRole.SEQUENCE_START,
        "Apricot Muffins",
        full_transcript="Apricot Muffins\n2 cups flour\n1 cup chopped apricots\nMix dry ingredients.",
        ocr_confidence=0.95,
        has_ingredients=True,
        has_directions=True,
    )
    terse_back_short = _fp(
        "b_short",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        looks_like_back=True,
        full_transcript="Bake at 350F for 20 minutes.",
        ocr_confidence=0.95,
        has_directions=True,
    )
    note_no_sections = _fp(
        "b_note",
        CardRole.UNKNOWN,
        None,
        content_category="continuation_or_note",
        full_transcript="This recipe was copied from Aunt Clara's notebook and works best in a seasoned cast iron pan during winter.",
        ocr_confidence=0.95,
        has_ingredients=False,
        has_directions=False,
    )
    full_back = _fp(
        "b_full",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        looks_like_back=True,
        full_transcript="Fold chopped apricots into batter gently.\nSpoon into greased tins.\nBake at 375F for 22 minutes.",
        ocr_confidence=0.94,
        has_directions=True,
    )

    assert _can_use_text_first([anchor, terse_back_short]) is False
    assert _can_use_text_first([anchor, note_no_sections]) is False
    assert _can_use_text_first([anchor, full_back]) is True


@pytest.mark.asyncio
async def test_set_verifier_forces_multimodal_for_terse_back_candidate() -> None:
    anchor = _fp(
        "a1",
        CardRole.SEQUENCE_START,
        "Plum Crumble",
        full_transcript="Plum Crumble\n4 cups sliced plums\n1 cup rolled oats\nLayer fruit in buttered dish.",
        ocr_confidence=0.95,
        has_ingredients=True,
        has_directions=True,
    )
    terse_back = _fp(
        "b1",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        looks_like_back=True,
        content_category="continuation_or_note",
        full_transcript="Bake 30 min at 375F.",
        ocr_confidence=0.95,
        has_ingredients=False,
        has_directions=False,
    )
    client = ScriptedLLMClient([
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Bake 30 min at 375F."],
            confidence=0.91,
        )
    ])
    sv = SetVerifier(llm_client=client, settings=Settings(gemini_api_key=None))
    images = _MemImages({"a1": DUMMY_JPEG, "b1": DUMMY_JPEG})
    res = await sv.verify(anchor, [terse_back], images=images)

    assert len(client.requests) == 1
    req = client.requests[0]
    assert req.metadata.get("mode") == "multimodal"
    assert sum(1 for p in req.parts if isinstance(p, ImagePart)) == 2
    joined = "\n".join(p.text for p in req.parts if isinstance(p, TextPart))
    assert "Full verbatim transcript:" in joined
    assert res.continuations == ["b1"]


@pytest.mark.asyncio
async def test_set_verifier_verify_and_batch_bypass_text_first_on_show_through(monkeypatch) -> None:
    anchor = _fp(
        "st_a",
        CardRole.SEQUENCE_START,
        "Hazelnut Torte",
        full_transcript="Hazelnut Torte\n2 cups ground hazelnuts\n6 eggs separated\n1 cup superfine sugar",
        ocr_confidence=0.95,
        has_ingredients=True,
        has_directions=True,
    )
    cand = _fp(
        "st_b",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        looks_like_back=True,
        full_transcript="Beat egg whites to stiff peaks and fold carefully into the nut mixture.\nBake 45 minutes at 350F.",
        ocr_confidence=0.95,
        has_directions=True,
    )
    assert _can_use_text_first([anchor, cand]) is True

    monkeypatch.setattr("recipeboxer.vision.physical_pairing.show_through_score", lambda a, b: 0.22)
    images = _MemImages({"st_a": DUMMY_JPEG, "st_b": DUMMY_JPEG})

    # Single verify() bypasses text-first -> multimodal
    client = ScriptedLLMClient([
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Hazelnut Torte"],
            confidence=0.93,
        )
    ])
    sv = SetVerifier(llm_client=client, settings=Settings(gemini_api_key=None))
    ver = await sv.verify(anchor, [cand], images=images)
    assert len(client.requests) == 1
    assert client.requests[0].metadata.get("mode") == "multimodal"
    assert sum(1 for p in client.requests[0].parts if isinstance(p, ImagePart)) == 2
    assert ver.continuations == ["st_b"]

    # Batch verify_batch() also bypasses text-first -> multimodal
    batch_client = _BatchStubClient([
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Hazelnut Torte"],
            confidence=0.93,
        )
    ])
    sv_batch = SetVerifier(llm_client=batch_client, settings=Settings(gemini_api_key=None))
    batch_res = await sv_batch.verify_batch([(anchor, [cand])], images=images)
    assert len(batch_client.batch_calls) == 1
    batch_req = batch_client.batch_calls[0][0]
    assert batch_req.metadata.get("mode") == "multimodal"
    assert sum(1 for p in batch_req.parts if isinstance(p, ImagePart)) == 2
    assert batch_res[0].continuations == ["st_b"]


# ---------------------------------------------------------------------------
# 6. Prompt updates verification
# ---------------------------------------------------------------------------


def test_prompt_updates_present_in_registry() -> None:
    clear_prompt_cache()
    fp_text = get_prompt("fingerprint_v2").text
    assert "actual ingredients, measurements, or preparation steps" in fp_text
    assert "bare grocery/shopping/baking/menu stubs" in fp_text
    assert 'label: "(continuation)"' in fp_text

    sv1_text = get_prompt("set_verify_v1").text
    sv2_text = get_prompt("set_verify_v2").text
    for txt in (sv1_text, sv2_text):
        assert "bleed-through" in txt.lower()
        assert "back-of-card cooking note" in txt.lower()
