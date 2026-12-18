"""Tests for Phase 1 Wave 1: Backend EXIF & Scan-Order Signals.

Verifies:
1. Fixed ``capture_gap`` prior monotonicity (0..30s peak, 5s > 30min, never strongly penalizing large gaps).
2. ``_compute_capture_gap`` ignores non-EXIF sources (returns ``raw=None`` when ``source != "exif"``).
3. EXIF ``taken_at`` ordering before ``natural_sort_index`` and immediate forward neighbor (``r -> r+1``)
   retention in ``ranked_candidates`` even on homogeneous decks.
4. ``ScanOrderMode.SPLIT_STACK`` (``i, i + N//2``) and ``ScanOrderMode.SPLIT_STACK_REVERSED`` (``i, N - 1 - i``)
   candidate pool injection and retention.
5. ``ScanOrderMode.UNORDERED`` default and shuffle invariance across ``ranked_candidates`` and ``GroupingEngine``.
6. ``GroupingEngine.group`` sequential positive-only tie-breaker subordinate to ``guards.py`` and ``SetVerifier``.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Dict, List

import numpy as np
import pytest

from recipeboxer.config import Settings
from recipeboxer.correlation.background import DEFAULT_PRIORS, BinnedDistribution, DeckBackground
from recipeboxer.correlation.engine import GroupingEngine
from recipeboxer.correlation.evidence import _compute_capture_gap, pair_evidence
from recipeboxer.correlation.linkmodel import (
    LINK_FEATURES,
    MULTI_FEATURES,
    RANK_FEATURES,
    SINGLE_FEATURES,
    LogisticModel,
    Up3Models,
)
from recipeboxer.correlation.ranking import capture_order_indices, ranked_candidates
from recipeboxer.models.correlation import SetVerification
from recipeboxer.models.domain import BoundaryText, CardRole, VisualFingerprint
from recipeboxer.models.features import CaptureMeta, PixelFeatures
from recipeboxer.models.pipeline import PipelineStartRequest, ScanOrderMode


class _EmptyImageProvider:
    def get(self, card_id: str) -> bytes:
        return b""


class _StubVerifier:
    def __init__(self, cont: Dict[str, List[str]] | None = None, rejected_all: bool = False) -> None:
        self.cont = cont or {}
        self.rejected_all = rejected_all
        self.calls: List[tuple] = []

    async def verify(self, anchor, candidates, images=None):
        cids = [c.card_id for c in candidates]
        self.calls.append((anchor.card_id, cids))
        conts = [] if self.rejected_all else [c for c in self.cont.get(anchor.card_id, []) if c in cids]
        rejs = [c for c in cids if c not in conts]
        return SetVerification(
            anchor=anchor.card_id,
            continuations=conts,
            rejected=rejs,
            evidence_quotes=["step continues"] if conts else [],
            verified_quotes=["step continues"] if conts else [],
            confidence=0.90 if conts else 0.20,
            model="stub",
            prompt_id="set_verify_v1",
            prompt_version="v1",
        )


def _make_fp(
    card_id: str,
    *,
    role: CardRole = CardRole.UNKNOWN,
    title: str | None = None,
    first_lines: list[str] | None = None,
    last_lines: list[str] | None = None,
    has_ingredients: bool = False,
    has_directions: bool = False,
    text_cut_off_end: bool = False,
    text_cut_off_start: bool = False,
    looks_like_back: bool = False,
    capture: CaptureMeta | None = None,
    paper_lab: tuple[float, float, float] = (95.0, -1.0, 12.0),
) -> VisualFingerprint:
    return VisualFingerprint(
        card_id=card_id,
        image_path=f"/fake/{card_id}.jpg",
        sha256_hash=card_id.ljust(64, "0")[:64],
        role=role,
        visible_title=title,
        first_lines=first_lines or [],
        last_lines=last_lines or [],
        has_ingredients=has_ingredients,
        has_directions=has_directions,
        text_cut_off_end=text_cut_off_end,
        text_cut_off_start=text_cut_off_start,
        looks_like_back=looks_like_back,
        boundary_text=BoundaryText(
            first_line=(first_lines[0] if first_lines else ""),
            last_line=(last_lines[-1] if last_lines else ""),
        ),
        pixel=PixelFeatures(
            paper_lab=paper_lab,
            ruling_kind="lined",
            ruling_spacing_px=26.0,
            ink_hues=[220.0],
            aspect_ratio=1.5,
        ),
        capture=capture,
    )


def _make_models(*, rank_intercept: float = -1.0, link_intercept: float = 0.0) -> Up3Models:
    rank = LogisticModel(RANK_FEATURES, coef=np.zeros(len(RANK_FEATURES)), intercept=rank_intercept)
    rank.coef[RANK_FEATURES.index("a_expects_cont")] = 1.5
    link = LogisticModel(LINK_FEATURES, coef=np.zeros(len(LINK_FEATURES)), intercept=link_intercept)
    link.coef[LINK_FEATURES.index("sv_pos_direct")] = 5.0
    link.coef[LINK_FEATURES.index("sv_neg")] = -5.0
    single = LogisticModel(SINGLE_FEATURES, coef=np.zeros(len(SINGLE_FEATURES)), intercept=1.0)
    multi = LogisticModel(MULTI_FEATURES, coef=np.zeros(len(MULTI_FEATURES)), intercept=1.0)
    return Up3Models({"pre": rank, "rank": rank, "link": link, "single": single, "multi": multi})


# ============================================================================
# 1. Fixed capture_gap Prior Monotonicity & Soft Tail
# ============================================================================

def test_capture_gap_prior_monotonic_and_short_peaked() -> None:
    prior = DEFAULT_PRIORS["capture_gap"]
    assert prior.prior_type != "linear_ramp"

    probs = prior.compute_prior_bin_probs()
    # Peak probability must be in the 0..30s bin (strictly higher than negative or >30s bins)
    dist = BinnedDistribution.from_samples([], prior)

    p_5s = float(probs[dist.get_bin_index(5.0)])
    p_25s = float(probs[dist.get_bin_index(25.0)])
    p_60s = float(probs[dist.get_bin_index(60.0)])
    p_5m = float(probs[dist.get_bin_index(300.0)])
    p_30m = float(probs[dist.get_bin_index(1800.0)])

    assert p_5s == pytest.approx(p_25s)
    assert p_5s > p_60s > p_5m > p_30m
    assert p_5s == float(np.max(probs))

    # On a real deck with spread timestamps, log_lr(5s) > log_lr(30min) and large gaps are not harshly penalized
    t0 = datetime(2026, 5, 1, 10, 0, 0, tzinfo=timezone.utc)
    deck = [
        _make_fp(
            f"c_{i:02d}",
            capture=CaptureMeta(
                taken_at=t0 + timedelta(seconds=i * 200),
                source="exif",
                natural_sort_index=i,
            ),
        )
        for i in range(10)
    ]
    bg = DeckBackground.fit(deck)
    llr_5s = bg.log_lr("capture_gap", 5.0)
    llr_30m = bg.log_lr("capture_gap", 1800.0)
    llr_2h = bg.log_lr("capture_gap", 7200.0)

    assert llr_5s is not None and llr_30m is not None and llr_2h is not None
    assert llr_5s > llr_30m
    assert llr_30m >= -0.5
    assert llr_2h >= -0.5


# ============================================================================
# 2. mtime Ignored in _compute_capture_gap
# ============================================================================

@pytest.mark.parametrize(
    "src_a,src_b,expect_none",
    [
        ("mtime", "mtime", True),
        ("exif", "mtime", True),
        ("mtime", "exif", True),
        ("none", "exif", True),
        ("exif", "exif", False),
    ],
)
def test_compute_capture_gap_ignores_non_exif(src_a: str, src_b: str, expect_none: bool) -> None:
    t0 = datetime(2026, 5, 1, 12, 0, 0, tzinfo=timezone.utc)
    fa = _make_fp("a", capture=CaptureMeta(taken_at=t0, source=src_a, natural_sort_index=0))
    fb = _make_fp("b", capture=CaptureMeta(taken_at=t0 + timedelta(seconds=12), source=src_b, natural_sort_index=1))

    gap = _compute_capture_gap(fa, fb)
    if expect_none:
        assert gap is None
    else:
        assert gap == pytest.approx(12.0)

    bg = DeckBackground.fit([fa, fb])
    ev = pair_evidence(fa, fb, bg)
    cap_feat = next(f for f in ev.features if f.name == "capture_gap")
    if expect_none:
        assert cap_feat.raw is None
        assert cap_feat.log_lr is None
    else:
        assert cap_feat.raw == pytest.approx(12.0)


# ============================================================================
# 3. EXIF Ordering Before natural_sort_index & Forward Neighbor Retention
# ============================================================================

def test_exif_ordered_forward_neighbor_retention_on_homogeneous_deck() -> None:
    """In a homogeneous deck, EXIF taken_at orders cards before natural_sort_index and r -> r+1 is retained."""
    t0 = datetime(2026, 5, 1, 14, 0, 0, tzinfo=timezone.utc)
    n = 14
    # Deliberately invert natural_sort_index relative to EXIF taken_at
    # Chronological EXIF order is: card_00, card_01, ..., card_13
    fps: List[VisualFingerprint] = []
    for i in range(n):
        fps.append(
            _make_fp(
                f"opaque_{i:02d}",
                role=CardRole.UNKNOWN,
                title=None,
                first_lines=["1 cup sugar", "mix well"],
                last_lines=["bake at 350F"],
                capture=CaptureMeta(
                    taken_at=t0 + timedelta(seconds=i * 10),
                    source="exif",
                    natural_sort_index=n - 1 - i,
                ),
            )
        )

    # Verify capture_order_indices follows EXIF taken_at, not natural_sort_index
    shuffled = list(fps)
    random.Random(7).shuffle(shuffled)
    ordered_ids = [shuffled[idx].card_id for idx in capture_order_indices(shuffled)]
    assert ordered_ids == [f"opaque_{i:02d}" for i in range(n)]

    # Use a rank model that gives identical logits to all pairs on this homogeneous deck
    # and k_max=3 (smaller than N-1=13) so without retention most r -> r+1 edges would be pruned by card_id sort!
    models = _make_models()
    rank_m = LogisticModel(RANK_FEATURES, coef=np.zeros(len(RANK_FEATURES)), intercept=-5.0)
    bg = DeckBackground.fit(shuffled)

    screening = ranked_candidates(
        shuffled,
        bg,
        models.get("pre"),
        rank_m,
        pool_m=3,
        k_min=1,
        k_max=3,
        p_keep=0.50,
    )

    for r in range(n - 1):
        cid = f"opaque_{r:02d}"
        fwd_id = f"opaque_{r + 1:02d}"
        cand_targets = [ev.b for ev in screening.candidates[cid]]
        assert len(cand_targets) <= 3
        assert fwd_id in cand_targets, f"Immediate forward neighbor {cid} -> {fwd_id} was pruned from {cand_targets}"


# ============================================================================
# 4. ScanOrderMode: split_stack & split_stack_reversed Candidate Injection
# ============================================================================

def test_scan_order_mode_defaults_and_split_stack_injection() -> None:
    assert ScanOrderMode.UNORDERED.value == "unordered"
    req = PipelineStartRequest(scans_dir="/tmp/cards")
    assert req.scan_order_mode == ScanOrderMode.UNORDERED

    t0 = datetime(2026, 5, 1, 15, 0, 0, tzinfo=timezone.utc)
    n = 16  # 8 fronts followed by 8 backs
    fps = [
        _make_fp(
            f"item_{i:02d}",
            first_lines=["1 tsp salt", "stir gently"],
            last_lines=["serve warm"],
            capture=CaptureMeta(
                taken_at=t0 + timedelta(seconds=i * 5),
                source="exif",
                natural_sort_index=i,
            ),
        )
        for i in range(n)
    ]

    # Shuffle input list to verify capture-order pairing works regardless of input list order
    shuffled = list(fps)
    random.Random(19).shuffle(shuffled)
    bg = DeckBackground.fit(shuffled)
    flat_rank = LogisticModel(RANK_FEATURES, coef=np.zeros(len(RANK_FEATURES)), intercept=-5.0)

    # split_stack: (i, i + N//2) injected into pool & retained in candidates
    res_split = ranked_candidates(
        shuffled,
        bg,
        flat_rank,
        flat_rank,
        pool_m=2,
        k_min=1,
        k_max=3,
        p_keep=0.50,
        scan_order_mode=ScanOrderMode.SPLIT_STACK,
    )
    for i in range(n // 2):
        front_id = f"item_{i:02d}"
        back_id = f"item_{i + n // 2:02d}"
        assert (front_id, back_id) in res_split.evidence
        assert back_id in [ev.b for ev in res_split.candidates[front_id]]

    # split_stack_reversed: (i, N - 1 - i) injected into pool & retained in candidates
    res_rev = ranked_candidates(
        shuffled,
        bg,
        flat_rank,
        flat_rank,
        pool_m=2,
        k_min=1,
        k_max=3,
        p_keep=0.50,
        scan_order_mode="split_stack_reversed",
    )
    for i in range(n):
        j = n - 1 - i
        if i == j:
            continue
        cid = f"item_{i:02d}"
        partner_id = f"item_{j:02d}"
        assert (cid, partner_id) in res_rev.evidence
        assert partner_id in [ev.b for ev in res_rev.candidates[cid]]


# ============================================================================
# 5. Unordered Shuffle Invariance (ranked_candidates & GroupingEngine)
# ============================================================================

@pytest.mark.asyncio
async def test_unordered_shuffle_invariance_end_to_end() -> None:
    t0 = datetime(2026, 5, 1, 16, 0, 0, tzinfo=timezone.utc)
    fps: List[VisualFingerprint] = []
    # 12 cards: 2 multi-card recipes + 8 standalone cards
    fps.append(_make_fp(
        "c_00", role=CardRole.SEQUENCE_START, title="Apple Crisp",
        first_lines=["Apple Crisp", "4 apples sliced"], last_lines=["Mix oats and"],
        has_ingredients=True, text_cut_off_end=True,
        capture=CaptureMeta(taken_at=t0, source="exif", natural_sort_index=0),
    ))
    fps.append(_make_fp(
        "c_01", role=CardRole.SEQUENCE_CONTINUATION,
        first_lines=["brown sugar together."], last_lines=["Bake at 375F for 40 min."],
        has_directions=True, text_cut_off_start=True, looks_like_back=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=8), source="exif", natural_sort_index=1),
    ))
    for i in range(2, 12):
        fps.append(_make_fp(
            f"c_{i:02d}", role=CardRole.STANDALONE, title=f"Soup {i}",
            first_lines=[f"Soup {i}", "2 cups broth"], last_lines=["Simmer 20 min."],
            has_ingredients=True, has_directions=True,
            capture=CaptureMeta(taken_at=t0 + timedelta(seconds=i * 60), source="exif", natural_sort_index=i),
        ))

    shuffled = list(fps)
    random.Random(101).shuffle(shuffled)

    models = _make_models()
    ver1 = _StubVerifier({"c_00": ["c_01"]})
    ver2 = _StubVerifier({"c_00": ["c_01"]})
    eng1 = GroupingEngine(set_verifier=ver1, models=models)
    eng2 = GroupingEngine(set_verifier=ver2, models=models)

    res1 = await eng1.group(fps, _EmptyImageProvider(), settings=Settings(gemini_api_key=None))
    res2 = await eng2.group(shuffled, _EmptyImageProvider(), settings=Settings(gemini_api_key=None))

    assert res1.stats["scan_order_mode"] == "unordered"
    assert res1.chains == res2.chains
    links1 = {(e.a, e.b): e.p_link for e in res1.evidence}
    links2 = {(e.a, e.b): e.p_link for e in res2.evidence}
    assert links1 == links2


# ============================================================================
# 6. Sequential Tie-Breaker & Subordination to guards.py / SetVerifier
# ============================================================================

@pytest.mark.asyncio
async def test_sequential_tie_breaker_subordinate_to_guards_and_set_verifier() -> None:
    """Sequential mode gives small positive tie-breaker for delta==+1 & EXIF gap<=30s,
    never penalizes non-adjacent pairs, and never overrides starts_new_recipe, is_nonrecipe, or SetVerifier.
    """
    t0 = datetime(2026, 5, 1, 18, 0, 0, tzinfo=timezone.utc)

    # 0 -> 1: valid continuation candidate, delta == +1, EXIF gap = 10s (<= 30s) -> gets tie-breaker
    c0 = _make_fp(
        "seq_0", role=CardRole.SEQUENCE_START, title="Berry Tart",
        first_lines=["Berry Tart", "1 cup flour"], last_lines=["Press into pan and"],
        has_ingredients=True, text_cut_off_end=True,
        capture=CaptureMeta(taken_at=t0, source="exif", natural_sort_index=0),
    )
    c1 = _make_fp(
        "seq_1", role=CardRole.SEQUENCE_CONTINUATION,
        first_lines=["chill 30 minutes."], last_lines=["Fill with berries."],
        has_directions=True, text_cut_off_start=True, looks_like_back=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=10), source="exif", natural_sort_index=1),
    )
    # 1 -> 2: delta == +1, EXIF gap = 10s, BUT c2 visibly starts a NEW recipe ("Peach Cobbler") -> starts_new_recipe guard blocks!
    c2 = _make_fp(
        "seq_2", role=CardRole.SEQUENCE_START, title="Peach Cobbler",
        first_lines=["Peach Cobbler", "4 peaches sliced"], last_lines=["Bake until bubbly."],
        has_ingredients=True, has_directions=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=20), source="exif", natural_sort_index=2),
    )
    # 2 -> 3: delta == +1, EXIF gap = 10s, BUT c3 is a nonrecipe card -> is_nonrecipe guard blocks!
    c3 = _make_fp(
        "seq_3", role=CardRole.UNKNOWN, title=None,
        first_lines=["Grocery coupon 20% off"], last_lines=["Valid through Friday"],
        has_ingredients=False, has_directions=False,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=30), source="exif", natural_sort_index=3),
    )
    # 4 -> 5: delta == +1, EXIF gap = 10s, BUT SetVerifier rejects (seq_4, seq_5) -> SetVerifier blocks!
    c4 = _make_fp(
        "seq_4", role=CardRole.SEQUENCE_START, title="Corn Bread",
        first_lines=["Corn Bread", "1 cup cornmeal"], last_lines=["Pour batter and"],
        has_ingredients=True, text_cut_off_end=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=100), source="exif", natural_sort_index=4),
    )
    c5 = _make_fp(
        "seq_5", role=CardRole.SEQUENCE_CONTINUATION,
        first_lines=["spread frosting on top."], last_lines=["Serve chilled."],
        has_directions=True, text_cut_off_start=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=110), source="exif", natural_sort_index=5),
    )
    # 6 -> 7: delta == +1, EXIF gap = 120s (> 30s) -> NO tight EXIF tie-breaker
    c6 = _make_fp(
        "seq_6", role=CardRole.SEQUENCE_START, title="Oat Cookies",
        first_lines=["Oat Cookies", "2 cups oats"], last_lines=["Drop by spoonfuls and"],
        has_ingredients=True, text_cut_off_end=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=200), source="exif", natural_sort_index=6),
    )
    c7 = _make_fp(
        "seq_7", role=CardRole.SEQUENCE_CONTINUATION,
        first_lines=["bake 12 minutes."], last_lines=["Cool on wire rack."],
        has_directions=True, text_cut_off_start=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=320), source="exif", natural_sort_index=7),
    )
    # 8, 9: filler cards to reach >= MIN_CARDS_FITTED (10)
    c8 = _make_fp(
        "seq_8", role=CardRole.STANDALONE, title="Tea Punch",
        first_lines=["Tea Punch", "1 qt tea"], last_lines=["Serve over ice."],
        has_ingredients=True, has_directions=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=500), source="exif", natural_sort_index=8),
    )
    c9 = _make_fp(
        "seq_9", role=CardRole.STANDALONE, title="Garlic Toast",
        first_lines=["Garlic Toast", "1 loaf bread"], last_lines=["Broil 2 minutes."],
        has_ingredients=True, has_directions=True,
        capture=CaptureMeta(taken_at=t0 + timedelta(seconds=600), source="exif", natural_sort_index=9),
    )

    fps = [c0, c1, c2, c3, c4, c5, c6, c7, c8, c9]
    models = _make_models(link_intercept=-0.2)

    # SetVerifier returns empty continuations for everyone except rejected explicitly on seq_4 -> seq_5
    # For seq_0 -> seq_1, pass a verifier that neither confirms nor rejects (e.g. SetVerification with empty lists)
    class _SelectiveVerifier:
        async def verify(self, anchor, candidates, images=None):
            cids = [c.card_id for c in candidates]
            if anchor.card_id == "seq_4":
                return SetVerification(
                    anchor=anchor.card_id,
                    continuations=[],
                    rejected=cids,
                    confidence=0.9,
                    model="stub",
                    prompt_id="set_verify_v1",
                    prompt_version="v1",
                )
            return SetVerification(
                anchor=anchor.card_id,
                continuations=[],
                rejected=[],
                confidence=0.5,
                model="stub",
                prompt_id="set_verify_v1",
                prompt_version="v1",
            )

    eng_unord = GroupingEngine(set_verifier=_SelectiveVerifier(), models=models)
    eng_seq = GroupingEngine(set_verifier=_SelectiveVerifier(), models=models)

    res_unord = await eng_unord.group(
        fps, _EmptyImageProvider(), settings=Settings(gemini_api_key=None), scan_order_mode=ScanOrderMode.UNORDERED
    )
    res_seq = await eng_seq.group(
        fps, _EmptyImageProvider(), settings=Settings(gemini_api_key=None), scan_order_mode=ScanOrderMode.SEQUENTIAL
    )

    p_unord = {(e.a, e.b): e.p_link for e in res_unord.evidence}
    p_seq = {(e.a, e.b): e.p_link for e in res_seq.evidence}

    # 1. Valid delta == +1 with tight EXIF gap <= 30s receives small positive tie-breaker
    assert p_seq[("seq_0", "seq_1")] > p_unord[("seq_0", "seq_1")]
    assert p_seq[("seq_0", "seq_1")] - p_unord[("seq_0", "seq_1")] == pytest.approx(0.05, abs=1e-4)

    # 2. starts_new_recipe (seq_1 -> seq_2) and is_nonrecipe (seq_2 -> seq_3) remain gated <= 0.02
    assert p_seq[("seq_1", "seq_2")] <= 0.02
    assert p_seq[("seq_2", "seq_3")] <= 0.02

    # 3. SetVerifier rejection (seq_4 -> seq_5) is never overridden
    assert p_seq[("seq_4", "seq_5")] == p_unord[("seq_4", "seq_5")]

    # 4. Wide EXIF gap > 30s (seq_6 -> seq_7, 120s) receives no tie-breaker
    assert p_seq[("seq_6", "seq_7")] == p_unord[("seq_6", "seq_7")]

    # 5. Non-adjacent pair (seq_0 -> seq_8) receives zero penalty
    assert p_seq[("seq_0", "seq_8")] == p_unord[("seq_0", "seq_8")]
