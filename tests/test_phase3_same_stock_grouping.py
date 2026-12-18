"""Offline tests for Phase 3 same-stock false-split reduction.

Pins generic behavior across:
1. SetVerifier quote validation (prefix stripping, ellipsis matching, hallucination detection)
   and multimodal full_transcript + chain_context forwarding.
2. DeckBackground collection-relative deck_idf calculation and content_xref weighting.
3. ranked_candidates lexical/continuation pool & adaptive-k retrieval (order-invariant).
4. GroupingEngine asymmetric negative edge handling, continuation-title anchors, and
   chain-aware Pass 2 continuation rescue without false merges.
"""

from __future__ import annotations

from typing import Any, List, Optional
from unittest.mock import patch

import numpy as np
import pytest

from recipeboxer.ai.client import ImagePart, TextPart
from recipeboxer.ai.replay import ScriptedLLMClient
from recipeboxer.config import Settings
from recipeboxer.correlation.background import DeckBackground
from recipeboxer.correlation.engine import GroupingEngine, _is_candidate_anchor
from recipeboxer.correlation.evidence import pair_evidence
from recipeboxer.correlation.guards import has_continuation_title
from recipeboxer.correlation.linkmodel import (
    LINK_FEATURES,
    MULTI_FEATURES,
    RANK_FEATURES,
    SINGLE_FEATURES,
    LogisticModel,
    Up3Models,
)
from recipeboxer.correlation.ranking import ranked_candidates
from recipeboxer.correlation.semantic import (
    SetVerificationResponse,
    SetVerifier,
    _validate_evidence_quotes,
    compute_set_verify_cache_key,
)
from recipeboxer.models.correlation import SetVerification
from recipeboxer.models.domain import (
    CardRole,
    PaperColorInfo,
    PaperRulingInfo,
    PaperRulingType,
    VisualFingerprint,
)
from recipeboxer.models.features import CaptureMeta, PixelFeatures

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
    def __init__(self, data: Optional[dict] = None) -> None:
        self._data = dict(data or {})

    def get(self, card_id: str) -> bytes:
        return self._data.get(card_id, b"")


def _fp(
    cid: str,
    role: CardRole = CardRole.STANDALONE,
    title: Optional[str] = None,
    *,
    full_transcript: Optional[str] = None,
    first_lines: Optional[List[str]] = None,
    last_lines: Optional[List[str]] = None,
    illegible_spans: Optional[List[str]] = None,
    ocr_confidence: Optional[float] = 0.92,
    has_ingredients: Optional[bool] = None,
    has_directions: Optional[bool] = None,
    looks_like_back: Optional[bool] = None,
    text_cut_off_start: Optional[bool] = None,
    text_cut_off_end: Optional[bool] = None,
    natural_sort_index: Optional[int] = None,
) -> VisualFingerprint:
    cap = CaptureMeta(source="natural", natural_sort_index=natural_sort_index) if natural_sort_index is not None else None
    return VisualFingerprint(
        card_id=cid,
        image_path=f"/synthetic/{cid}.jpg",
        sha256_hash=f"{cid:0<64}"[:64].replace("-", "a"),
        role=role,
        visible_title=title,
        first_lines=first_lines or [],
        last_lines=last_lines or [],
        full_transcript=full_transcript,
        illegible_spans=illegible_spans or [],
        ocr_confidence=ocr_confidence,
        has_ingredients=has_ingredients,
        has_directions=has_directions,
        looks_like_back=looks_like_back,
        text_cut_off_start=text_cut_off_start,
        text_cut_off_end=text_cut_off_end,
        capture=cap,
        paper_color=PaperColorInfo(tone_name="CREAM", hex_approx="#F5EFE0", lab_l=93.0, lab_a=0.5, lab_b=7.5),
        ruling=PaperRulingInfo(has_ruling=True, ruling_type=PaperRulingType.STANDARD_RULED_BLUE),
        pixel=PixelFeatures(paper_lab=(93.0, 0.5, 7.5), ruling_kind="horizontal", ruling_spacing_px=24.0),
    )


def _homogeneous_models() -> Up3Models:
    rank = LogisticModel(RANK_FEATURES, coef=np.zeros(len(RANK_FEATURES)), intercept=-2.5)
    rank.coef[RANK_FEATURES.index("b_is_start")] = -2.0
    rank.coef[RANK_FEATURES.index("b_cont_header")] = -1.5
    rank.coef[RANK_FEATURES.index("a_expects_cont")] = 1.0
    link = LogisticModel(LINK_FEATURES, coef=np.zeros(len(LINK_FEATURES)), intercept=-4.0)
    link.coef[LINK_FEATURES.index("rank_logit")] = 0.6
    link.coef[LINK_FEATURES.index("sv_pos_direct")] = 3.5
    link.coef[LINK_FEATURES.index("sv_pos_chain")] = 6.0
    link.coef[LINK_FEATURES.index("sv_conf_pos")] = 2.5
    const_pos = lambda names, b: LogisticModel(names, coef=np.zeros(len(names)), intercept=b)  # noqa: E731
    return Up3Models({
        "pre": rank,
        "rank": rank,
        "link": link,
        "single": const_pos(SINGLE_FEATURES, 1.2),
        "multi": const_pos(MULTI_FEATURES, 1.4),
    })


# ---------------------------------------------------------------------------
# 1. Quote validation & SetVerifier multimodal/chain context
# ---------------------------------------------------------------------------
def test_validate_evidence_quotes_strips_labels_handles_ellipsis_and_rejects_fakes() -> None:
    a = _fp(
        "f1",
        CardRole.SEQUENCE_START,
        "Cardamom Pear Loaf",
        full_transcript="Cardamom Pear Loaf\n2 poached pears\nMix into batter until smooth.",
    )
    b = _fp(
        "f2",
        CardRole.SEQUENCE_CONTINUATION,
        "Card 2: Cardamom Pear Loaf (cont.)",
        full_transcript="Card 2: Cardamom Pear Loaf (cont.)\nBake at 350F for 45 minutes until golden.",
        looks_like_back=True,
    )
    quotes = [
        'Anchor: "Mix into batter until smooth."',
        "Candidate 2: Card 2: Cardamom Pear Loaf (cont.)",
        "Cardamom Pear Loaf ... Bake at 350F for 45 minutes",
        "Candidate 1: Stir in 3 cups anchovy brine",  # hallucinated!
    ]
    verified, unverified, unchecked = _validate_evidence_quotes(quotes, [a, b])
    assert quotes[0] in verified
    assert quotes[1] in verified
    assert quotes[2] in verified
    assert unverified == [quotes[3]]
    assert unchecked == []


def test_validate_evidence_quotes_uses_extra_chain_context() -> None:
    tail = _fp(
        "back1",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        full_transcript="Whisk until glossy ribbons form.",
        looks_like_back=True,
    )
    cand = _fp(
        "card2",
        CardRole.SEQUENCE_CONTINUATION,
        "Card 2: Star Anise Tart (cont.)",
        full_transcript="Card 2: Star Anise Tart (cont.)\nFold in ground star anise and chill.",
    )
    ctx = "Face 1:\nTitle: Star Anise Tart\n2 tsp ground star anise"
    v, u, unch = _validate_evidence_quotes(["Star Anise Tart ... Fold in ground star anise"], [tail, cand], extra_corpus=ctx)
    assert len(v) == 1
    assert u == []
    assert unch == []


@pytest.mark.asyncio
async def test_set_verifier_multimodal_includes_full_transcript_and_chain_context() -> None:
    anchor = _fp(
        "tail_back",
        CardRole.SEQUENCE_CONTINUATION,
        None,
        full_transcript="Simmer slowly until reduced by half.",
        illegible_spans=["smudge"],  # forces multimodal fallback instead of text-only
        looks_like_back=True,
    )
    cand = _fp(
        "next_front",
        CardRole.SEQUENCE_CONTINUATION,
        "Card 2: Apricot Glaze (cont.)",
        full_transcript="Card 2: Apricot Glaze (cont.)\nBrush warm glaze over tart.",
        ocr_confidence=0.95,
    )
    images = _MemImages({"tail_back": DUMMY_JPEG, "next_front": DUMMY_JPEG})
    client = ScriptedLLMClient([
        SetVerificationResponse(
            continuations=["Candidate 1"],
            rejected=[],
            evidence_quotes=["Apricot Glaze ... Brush warm glaze over tart."],
            confidence=0.92,
        )
    ])
    sv = SetVerifier(llm_client=client, settings=Settings(gemini_api_key=None))
    ctx = "Face 1:\nTitle: Apricot Glaze\n1 cup dried apricots"
    ver = await sv.verify(anchor, [cand], images=images, chain_context=ctx)

    assert len(client.requests) == 1
    req = client.requests[0]
    assert sum(1 for p in req.parts if isinstance(p, ImagePart)) == 2
    joined = "\n".join(p.text for p in req.parts if isinstance(p, TextPart))
    assert "Full verbatim transcript:" in joined
    assert "Simmer slowly until reduced by half." in joined
    assert "Prior recipe context" in joined
    assert "Title: Apricot Glaze" in joined
    assert ver.continuations == ["next_front"]
    assert ver.unverified_quotes == []
    assert ver.confidence == 0.92

    # Distinct cache keys with vs without chain_context
    k_plain = compute_set_verify_cache_key("h1", ["h2"], "m", "v2")
    k_ctx = compute_set_verify_cache_key("h1", ["h2"], "m", "v2", chain_context=ctx)
    assert k_plain != k_ctx


# ---------------------------------------------------------------------------
# 2. DeckBackground deck_idf & ranked_candidates lexical recall
# ---------------------------------------------------------------------------
def test_deck_background_idf_and_ranking_surfaces_homogeneous_pairs() -> None:
    # Build 30 same-stock homogeneous cards; pair ("c00", "c19") is separated by 19 cards
    # so capture proximity doesn't connect them, and shares rare ingredient + title continuation.
    fps: List[VisualFingerprint] = []
    for i in range(30):
        cid = f"c{i:02d}"
        if i == 0:
            fps.append(
                _fp(
                    cid,
                    CardRole.SEQUENCE_START,
                    "Quince Paste",
                    full_transcript="Quince Paste\n4 cups quinces peeled\n1 cup sugar butter salt water",
                    has_ingredients=True,
                    has_directions=True,
                    natural_sort_index=0,
                )
            )
        elif i == 19:
            fps.append(
                _fp(
                    cid,
                    CardRole.SEQUENCE_START,  # mislabeled by fingerprint as non-continuation
                    "Card 2: Quince Paste (cont.)",
                    full_transcript="Card 2: Quince Paste (cont.)\nCook quinces in copper pot until ruby thick.",
                    has_ingredients=False,
                    has_directions=True,
                    natural_sort_index=19,
                )
            )
        else:
            fps.append(
                _fp(
                    cid,
                    CardRole.STANDALONE,
                    f"Everyday Dish {i}",
                    full_transcript=f"Everyday Dish {i}\n1 cup sugar butter salt water\nBake until done.",
                    has_ingredients=True,
                    has_directions=True,
                    natural_sort_index=i,
                )
            )

    bg = DeckBackground.fit(fps)
    assert bg.deck_idf is not None
    # Rare token ("quince") must have strictly higher IDF than ubiquitous token ("sugar")
    assert bg.deck_idf["quince"] > bg.deck_idf["sugar"]

    ev_true = pair_evidence(fps[0], fps[19], bg)
    xref_true = next(f for f in ev_true.features if f.name == "content_xref")
    ev_other = pair_evidence(fps[0], fps[5], bg)
    xref_other = next(f for f in ev_other.features if f.name == "content_xref")
    assert (xref_true.raw or 0.0) > (xref_other.raw or 0.0)

    rank_m = _homogeneous_models().get("rank")
    scr = ranked_candidates(fps, bg, rank_m, rank_m, pool_m=6, k_min=2, k_max=6, p_keep=0.02)
    cand_targets = [ev.b for ev in scr.candidates["c00"]]
    assert "c19" in cand_targets

    # Verify rank_logit invariance to input list permutation
    scr_rev = ranked_candidates(list(reversed(fps)), DeckBackground.fit(list(reversed(fps))), rank_m, rank_m, pool_m=6, k_min=2, k_max=6, p_keep=0.02)
    assert scr.rank_logit[("c00", "c19")] == pytest.approx(scr_rev.rank_logit[("c00", "c19")], abs=1e-6)


# ---------------------------------------------------------------------------
# 3. GroupingEngine: continuation titles, asymmetric negatives & Pass 2 chain rescue
# ---------------------------------------------------------------------------
def test_has_continuation_title_and_candidate_anchor_detection() -> None:
    cont1 = _fp("k1", CardRole.SEQUENCE_START, "Card 2: Celery Soup (cont.)")
    cont2 = _fp("k2", CardRole.STANDALONE, "(CONTINUED - CELERY SOUP)")
    normal = _fp("k3", CardRole.STANDALONE, "Baby Back Ribs")
    assert has_continuation_title(cont1) is True
    assert has_continuation_title(cont2) is True
    assert has_continuation_title(normal) is False
    assert _is_candidate_anchor(cont1) is False
    assert _is_candidate_anchor(cont2) is False
    assert _is_candidate_anchor(normal) is True


@pytest.mark.asyncio
async def test_engine_asymmetric_negatives_and_pass2_chain_tail_rescue() -> None:
    # 12 homogeneous cards:
    # r_front -> r_back -> r_card2 forms a 3-face recipe where:
    # - r_front confirms r_back in Pass 1
    # - r_card2 ("Card 2: Parsnip Custard (cont.)") is unclaimed in Pass 1
    # - Pass 2 offers r_card2 to tail r_back WITH chain_context of r_front!
    # - Other 9 recipes stay strictly standalone (0 false merges).
    fps: List[VisualFingerprint] = [
        _fp(
            "r_front",
            CardRole.SEQUENCE_START,
            "Parsnip Custard",
            full_transcript="Parsnip Custard\n2 cups grated parsnips\n1 cup heavy cream\n1. Beat eggs.",
            has_ingredients=True,
            has_directions=True,
            natural_sort_index=0,
        ),
        _fp(
            "r_back",
            CardRole.SEQUENCE_CONTINUATION,
            None,
            full_transcript="2. Fold in grated parsnips and nutmeg.\nPour into buttered dish.",
            looks_like_back=True,
            has_ingredients=False,
            has_directions=True,
            natural_sort_index=1,
        ),
        _fp(
            "r_card2",
            CardRole.SEQUENCE_START,  # misclassified as start, but has continuation title
            "Card 2: Parsnip Custard (cont.)",
            full_transcript="Card 2: Parsnip Custard (cont.)\n3. Bake in water bath 40 minutes.",
            has_ingredients=False,
            has_directions=True,
            natural_sort_index=2,
        ),
    ]
    for i in range(9):
        fps.append(
            _fp(
                f"s{i}",
                CardRole.STANDALONE,
                f"Unrelated Loaf {i}",
                full_transcript=f"Unrelated Loaf {i}\n2 cups flour\nBake 30 minutes.",
                has_ingredients=True,
                has_directions=True,
                natural_sort_index=3 + i,
            )
        )

    class _ChainVerifier:
        def __init__(self) -> None:
            self.calls: List[tuple] = []

        async def verify(self, anchor, candidates, images=None, chain_context=None):
            cids = [c.card_id for c in candidates]
            self.calls.append((anchor.card_id, cids, chain_context))
            # Pass 1: r_front claims r_back only; r_back without context claims nothing;
            # Pass 2: r_back WITH chain_context mentioning Parsnip Custard claims r_card2!
            if anchor.card_id == "r_front" and "r_back" in cids:
                return SetVerification(
                    anchor="r_front",
                    continuations=["r_back"],
                    rejected=[c for c in cids if c != "r_back"],
                    evidence_quotes=["2 cups grated parsnips"],
                    verified_quotes=["2 cups grated parsnips"],
                    confidence=0.95,
                    model="stub",
                    prompt_id="set_verify_v1",
                    prompt_version="v1",
                )
            if anchor.card_id == "r_back" and chain_context and "Parsnip Custard" in chain_context and "r_card2" in cids:
                return SetVerification(
                    anchor="r_back",
                    continuations=["r_card2"],
                    rejected=[c for c in cids if c != "r_card2"],
                    evidence_quotes=["Card 2: Parsnip Custard (cont.)"],
                    verified_quotes=["Card 2: Parsnip Custard (cont.)"],
                    confidence=0.94,
                    model="stub",
                    prompt_id="set_verify_v2",
                    prompt_version="v2",
                )
            return SetVerification(
                anchor=anchor.card_id,
                continuations=[],
                rejected=cids,
                evidence_quotes=[],
                confidence=0.90,
                model="stub",
                prompt_id="set_verify_v1",
                prompt_version="v1",
            )

    ver = _ChainVerifier()
    eng = GroupingEngine(set_verifier=ver, models=_homogeneous_models())
    # Bypass random filename/disk noise; test pure grouping logic
    with patch.object(GroupingEngine, "GUARDS_ENABLED", True):
        res = await eng.group(fps, _MemImages(), settings=Settings(gemini_api_key=None))

    assert ["r_front", "r_back", "r_card2"] in res.chains
    assert any(cid == "r_back" and ctx and "Parsnip Custard" in ctx for cid, _cands, ctx in ver.calls)
    for i in range(9):
        assert [f"s{i}"] in res.chains
