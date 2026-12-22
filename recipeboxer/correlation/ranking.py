"""WP-UP3 candidate ranking: fitted, capture-order-free, scalable screening.

Pipeline (all generic; no filenames / hashes / corpus strings):
1. Cheap prefilter on ALL ordered pairs: text/structure-only ``pair_evidence`` (images=None, ~1 ms per
   pair) -> fitted ``pre`` logistic model. This replaces HEAD's TF-IDF/capture/header pool, which on
   homogeneous shuffled decks missed ~35% of true links before the SetVerifier ever saw them.
2. Pool = top-M successors of every card U top-M predecessors of every card U capture neighbours (+-1).
3. Full ``pair_evidence`` (with physical image features) on the pool only -> fitted ``rank`` model.
4. SetVerifier candidates per anchor = rank-ordered pool, adaptive k (k_min..k_max): candidates are kept
   while their fitted probability is >= ``p_keep`` (relative cut), so dense same-stock decks get more
   candidates and sparse/distinct decks fewer.

Capture order is NOT a model feature: it is only used to add two neighbours to the pool, so a shuffled
capture order cannot penalise true links (HEAD's ``sort_adjacency`` gave every non-adjacent pair -2.3).
"""

from __future__ import annotations

import math
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Set, Tuple, Union

import numpy as np

from recipeboxer.correlation.background import DeckBackground
from recipeboxer.correlation.evidence import is_grayscale_image_bytes, pair_evidence
from recipeboxer.correlation.linkmodel import (
    LogisticModel,
    _title_header_overlap,
    _titles_conflict,
    card_descriptor,
    rank_feature_vector,
)
from recipeboxer.ingestion.capture import _extract_time_seconds
from recipeboxer.models.correlation import PairEvidence
from recipeboxer.models.domain import VisualFingerprint
from recipeboxer.models.pipeline import ScanOrderMode

Edge = Tuple[str, str]


def normalize_scan_order_mode(scan_order_mode: Union[ScanOrderMode, str, None]) -> ScanOrderMode:
    """Normalizes string or enum scan_order_mode values, defaulting None to UNORDERED."""
    if scan_order_mode is None:
        return ScanOrderMode.UNORDERED
    if isinstance(scan_order_mode, ScanOrderMode):
        return scan_order_mode
    return ScanOrderMode(str(scan_order_mode).strip().lower())


def capture_sort_key(fp: VisualFingerprint, cid: str) -> Tuple[int, float, int, str]:
    """Deterministic capture-order sort key.

    Orders by EXIF ``taken_at`` (including subseconds) when ``CaptureMeta.source == "exif"``
    before ``natural_sort_index``, breaking ties by ``card_id`` so ordering is invariant to
    input list permutation.
    """
    cap = getattr(fp, "capture", None)
    if cap is not None:
        nat_raw = getattr(cap, "natural_sort_index", None)
        nat_idx = int(nat_raw) if nat_raw is not None else 0
        if getattr(cap, "source", None) == "exif":
            ts = _extract_time_seconds(cap)
            if ts is not None:
                return (0, float(ts), nat_idx, cid)
        if nat_raw is not None:
            return (1, 0.0, nat_idx, cid)
    return (2, 0.0, 0, cid)


def capture_order_indices(fps: List[VisualFingerprint]) -> List[int]:
    """Returns indices into ``fps`` sorted in deterministic capture order."""
    return sorted(range(len(fps)), key=lambda t: capture_sort_key(fps[t], fps[t].card_id))


def _apply_filter(ev: PairEvidence, feature_filter: Optional[Callable[[str], bool]]) -> PairEvidence:
    if feature_filter is not None:
        ev.features = [f for f in ev.features if feature_filter(f.name)]
        ev.total_log_lr = round(sum(f.weight * f.log_lr for f in ev.features if f.log_lr is not None), 4)
    return ev


class RankedScreening:
    """Result container for :func:`ranked_candidates`."""

    def __init__(self) -> None:
        self.candidates: Dict[str, List[PairEvidence]] = {}
        self.evidence: Dict[Edge, PairEvidence] = {}
        self.rank_logit: Dict[Edge, float] = {}
        self.pre_logit: Optional[np.ndarray] = None
        self.desc: Dict[str, Dict[str, float]] = {}
        self.stats: Dict[str, float] = {}

    def rank_p(self, edge: Edge) -> Optional[float]:
        z = self.rank_logit.get(edge)
        return None if z is None else 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, z))))


def ranked_candidates(
    fps: List[VisualFingerprint],
    background: DeckBackground,
    pre_model: LogisticModel,
    rank_model: LogisticModel,
    *,
    images=None,
    feature_filter: Optional[Callable[[str], bool]] = None,
    pool_m: int = 10,
    k_min: int = 3,
    k_max: int = 8,
    p_keep: float = 0.02,
    max_workers: int = 6,
    scan_order_mode: Union[ScanOrderMode, str] = ScanOrderMode.UNORDERED,
) -> RankedScreening:
    mode = normalize_scan_order_mode(scan_order_mode)
    out = RankedScreening()
    n = len(fps)
    ids = [fp.card_id for fp in fps]
    desc = [card_descriptor(fp) for fp in fps]
    out.desc = {cid: d for cid, d in zip(ids, desc)}
    if n < 2:
        out.candidates = {cid: [] for cid in ids}
        return out

    # Precompute grayscale card IDs once in O(N) when images are available so Step 1
    # prefilter and Step 3 full evidence handle color-front / grayscale-back pairs cleanly.
    grayscale_ids: Optional[Set[str]] = None
    img_bytes_by_idx: Dict[int, bytes] = {}
    if images is not None:
        grayscale_ids = set()
        for idx, cid in enumerate(ids):
            try:
                raw_b = images.get(cid)
            except Exception:
                raw_b = None
            if raw_b:
                img_bytes_by_idx[idx] = raw_b
                if is_grayscale_image_bytes(raw_b):
                    grayscale_ids.add(cid)

    # 1. All-pairs cheap prefilter (text/structure only) + lexical/continuation affinity.
    rows: List[Tuple[int, int]] = []
    X: List[np.ndarray] = []
    lex_scores = np.zeros((n, n), dtype=float)
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            evt = _apply_filter(
                pair_evidence(fps[i], fps[j], background, images=None, grayscale_ids=grayscale_ids),
                feature_filter,
            )
            X.append(rank_feature_vector(evt, desc[i], desc[j], fps[i], fps[j]))
            rows.append((i, j))
            if _titles_conflict(fps[i], fps[j]) < 0.5:
                feat_raw = {f.name: f.raw for f in evt.features if f.raw is not None}
                xref = float(feat_raw.get("content_xref", 0.0) or 0.0)
                step_c = float(feat_raw.get("step_continuity", 0.0) or 0.0)
                mark_c = float(feat_raw.get("marker_evidence", 0.0) or 0.0)
                sent_c = float(feat_raw.get("sentence_continuity", 0.0) or 0.0)
                title_ov = _title_header_overlap(fps[i], fps[j])
                lex_scores[i, j] = (
                    2.0 * title_ov
                    + 1.5 * xref
                    + (1.0 if step_c >= 0.95 else 0.0)
                    + (0.6 if mark_c >= 0.85 else 0.0)
                    + (0.5 if sent_c >= 0.90 else 0.0)
                )
    S = np.full((n, n), -np.inf)
    z = pre_model.logit(np.vstack(X))
    for (i, j), zz in zip(rows, z):
        S[i, j] = zz
    out.pre_logit = S

    # 2. Pool: top-M out U top-M in U lexical/continuation top-K U capture neighbours.
    m = min(pool_m, n - 1)
    lex_out_k = min(10, n - 1)
    lex_in_k = min(5, n - 1)
    pool: set = set()
    for i in range(n):
        top_out = sorted((j for j in range(n) if j != i), key=lambda j: (-float(S[i, j]), ids[j]))[:m]
        for j in top_out:
            pool.add((i, j))
        top_lex_out = sorted(
            (j for j in range(n) if j != i and lex_scores[i, j] > 0.25),
            key=lambda j: (-float(lex_scores[i, j]), ids[j]),
        )[:lex_out_k]
        for j in top_lex_out:
            pool.add((i, j))
    for j in range(n):
        top_in = sorted((i for i in range(n) if i != j), key=lambda i: (-float(S[i, j]), ids[i]))[:m]
        for i in top_in:
            pool.add((i, j))
        top_lex_in = sorted(
            (i for i in range(n) if i != j and lex_scores[i, j] > 0.25),
            key=lambda i: (-float(lex_scores[i, j]), ids[i]),
        )[:lex_in_k]
        for i in top_lex_in:
            pool.add((i, j))

    order = capture_order_indices(fps)
    rank_by_orig = {orig_idx: r for r, orig_idx in enumerate(order)}
    for r in range(n - 1):
        a, b = order[r], order[r + 1]
        pool.add((a, b))
        pool.add((b, a))

    if mode == ScanOrderMode.SPLIT_STACK:
        half = n // 2
        for i in range(half):
            j = i + half
            if j < n:
                a, b = order[i], order[j]
                if a != b:
                    pool.add((a, b))
                    pool.add((b, a))
    elif mode == ScanOrderMode.SPLIT_STACK_REVERSED:
        for i in range(n):
            j = n - 1 - i
            if i != j:
                a, b = order[i], order[j]
                pool.add((a, b))

    # Physical show-through pool augmentation for untitled back/note candidates (n <= 120).
    use_show_through = feature_filter is None or feature_filter("show_through")
    if images is not None and n <= 120 and use_show_through and img_bytes_by_idx:
        from recipeboxer.vision.physical_pairing import show_through_score

        st_targets_j = [
            j
            for j in range(n)
            if j in img_bytes_by_idx
            and (
                fps[j].looks_like_back is True
                or (desc[j]["has_title"] < 0.5 and desc[j]["no_recipe_sections"] >= 0.5)
            )
        ]
        if st_targets_j:
            def _score_st_pair(ij: Tuple[int, int]) -> Tuple[int, int, Optional[float]]:
                ii, jj = ij
                try:
                    sc = show_through_score(img_bytes_by_idx[ii], img_bytes_by_idx[jj])
                except Exception:
                    sc = None
                return ii, jj, sc

            workers_st = max(1, min(max_workers, (os.cpu_count() or 2)))

            pool_st_pairs: List[Tuple[int, int]] = []
            cand_anchors_by_j: Dict[int, List[int]] = {}
            for j in st_targets_j:
                cands_i = [
                    i
                    for i in range(n)
                    if i != j and i in img_bytes_by_idx and _titles_conflict(fps[i], fps[j]) < 0.5
                ]
                cand_anchors_by_j[j] = cands_i
                for i in cands_i:
                    if (i, j) in pool:
                        pool_st_pairs.append((i, j))

            if workers_st > 1 and len(pool_st_pairs) > 64:
                with ThreadPoolExecutor(max_workers=workers_st) as ex:
                    pool_st_res = list(ex.map(_score_st_pair, pool_st_pairs))
            else:
                pool_st_res = [_score_st_pair(ij) for ij in pool_st_pairs]

            st_scores_by_j: Dict[int, List[Tuple[float, int]]] = {j: [] for j in st_targets_j}
            strong_pool_count: Dict[int, int] = {j: 0 for j in st_targets_j}
            for i, j, sc in pool_st_res:
                if sc is not None and sc >= 0.12:
                    st_scores_by_j[j].append((float(sc), i))
                    if sc >= 0.35:
                        strong_pool_count[j] += 1

            extra_st_pairs: List[Tuple[int, int]] = []
            for j in st_targets_j:
                if strong_pool_count[j] >= 2:
                    continue
                for i in cand_anchors_by_j[j]:
                    if (i, j) not in pool:
                        extra_st_pairs.append((i, j))

            if extra_st_pairs:
                if workers_st > 1 and len(extra_st_pairs) > 64:
                    with ThreadPoolExecutor(max_workers=workers_st) as ex:
                        extra_st_res = list(ex.map(_score_st_pair, extra_st_pairs))
                else:
                    extra_st_res = [_score_st_pair(ij) for ij in extra_st_pairs]
                for i, j, sc in extra_st_res:
                    if sc is not None and sc >= 0.12:
                        st_scores_by_j[j].append((float(sc), i))

            for j, scored in st_scores_by_j.items():
                if not scored:
                    continue
                scored.sort(key=lambda item: (-item[0], ids[item[1]]))
                for _, i in scored[:2]:
                    pool.add((i, j))

    # 3. Full evidence on the pool -> rank model.
    pool_sorted = sorted(pool, key=lambda t: (ids[t[0]], ids[t[1]]))
    def _full(ij: Tuple[int, int]):
        i, j = ij
        ev = _apply_filter(
            pair_evidence(fps[i], fps[j], background, images=images, grayscale_ids=grayscale_ids),
            feature_filter,
        )
        return ev, rank_feature_vector(ev, desc[i], desc[j], fps[i], fps[j])

    # Physical (image) evidence dominates cost (FFT-based, releases the GIL) -> bounded thread pool.
    workers = max(1, min(max_workers, (os.cpu_count() or 2)))
    if workers > 1 and len(pool_sorted) > 64:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            full = list(ex.map(_full, pool_sorted))
    else:
        full = [_full(ij) for ij in pool_sorted]
    evs = [ev for ev, _ in full]
    Xf = [v for _, v in full]
    zf = rank_model.logit(np.vstack(Xf)) if Xf else np.zeros(0)
    by_anchor: Dict[str, List[Tuple[float, PairEvidence]]] = {cid: [] for cid in ids}
    for ev, zz in zip(evs, zf):
        edge = (ev.a, ev.b)
        out.evidence[edge] = ev
        out.rank_logit[edge] = float(zz)
        by_anchor[ev.a].append((float(zz), ev))

    # 4. Adaptive-k candidate lists (relative cut on fitted probability),
    # guaranteeing retention of the immediate capture-order forward neighbor (r -> r+1)
    # and mode-specific split-stack partners up to k_max.
    orig_by_id = {cid: idx for idx, cid in enumerate(ids)}
    for cid, lst in by_anchor.items():
        lst.sort(key=lambda t: (-t[0], t[1].b))
        chosen: List[PairEvidence] = []
        for rank_i, (zz, ev) in enumerate(lst[:k_max]):
            p = 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, zz))))
            if rank_i >= k_min and p < p_keep:
                break
            chosen.append(ev)

        r = rank_by_orig[orig_by_id[cid]]
        required_targets: List[str] = []
        if r + 1 < n:
            required_targets.append(ids[order[r + 1]])
        if mode == ScanOrderMode.SPLIT_STACK:
            half = n // 2
            if r < half and (r + half) < n:
                required_targets.append(ids[order[r + half]])
            elif n % 2 == 0 and r >= half:
                required_targets.append(ids[order[r - half]])
        elif mode == ScanOrderMode.SPLIT_STACK_REVERSED:
            partner_r = n - 1 - r
            if partner_r != r:
                required_targets.append(ids[order[partner_r]])

        # Ensure capture-order required_targets, top-3 lexical/continuation targets,
        # and top-1 physical show-through (>= 0.12) target fit in chosen[:k_max].
        a_idx = orig_by_id[cid]
        lex_targets = [
            ev.b
            for _, ev in sorted(
                ((lex_scores[a_idx, orig_by_id[ev.b]], ev) for _, ev in lst if lex_scores[a_idx, orig_by_id[ev.b]] >= 0.35),
                key=lambda item: (-float(item[0]), item[1].b),
            )[:3]
        ]
        st_candidates: List[Tuple[float, str]] = []
        if use_show_through:
            for _, ev in lst:
                b_idx = orig_by_id[ev.b]
                if _titles_conflict(fps[a_idx], fps[b_idx]) >= 0.5:
                    continue
                st_raw = next(
                    (float(f.raw) for f in ev.features if f.name == "show_through" and f.raw is not None),
                    None,
                )
                if st_raw is not None and st_raw >= 0.12:
                    st_candidates.append((st_raw, ev.b))
        st_candidates.sort(key=lambda item: (-item[0], item[1]))
        st_targets = [target_id for _, target_id in st_candidates[:1]]

        all_priority_targets = list(required_targets)
        for lt in lex_targets:
            if lt not in all_priority_targets:
                all_priority_targets.append(lt)
        for st_t in st_targets:
            if st_t not in all_priority_targets:
                all_priority_targets.append(st_t)

        if k_max > 0 and all_priority_targets:
            ev_by_target = {ev.b: ev for _, ev in lst}
            protected: Set[str] = set()
            for target_id in all_priority_targets:
                if any(ev.b == target_id for ev in chosen):
                    protected.add(target_id)
                    continue
                target_ev = ev_by_target.get(target_id)
                if target_ev is None:
                    continue
                if len(chosen) < k_max:
                    chosen.append(target_ev)
                    protected.add(target_id)
                else:
                    for idx in range(len(chosen) - 1, -1, -1):
                        if chosen[idx].b not in protected:
                            chosen[idx] = target_ev
                            protected.add(target_id)
                            break

        out.candidates[cid] = chosen
    out.stats = {
        "prefilter_pairs": float(len(rows)),
        "pool_pairs": float(len(pool_sorted)),
        "mean_k": float(np.mean([len(v) for v in out.candidates.values()])) if out.candidates else 0.0,
    }
    return out
