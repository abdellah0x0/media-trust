from __future__ import annotations

from dataclasses import dataclass

import numpy as np

_POPCOUNT = np.array([bin(value).count("1") for value in range(256)], dtype=np.uint8)


def hamming_matrix(query: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """Pairwise Hamming distances between two arrays of 64-bit hashes."""
    xor = np.bitwise_xor(query[:, None], reference[None, :])
    return _POPCOUNT[xor.view(np.uint8).reshape(*xor.shape, 8)].sum(axis=-1, dtype=np.int16)


@dataclass
class Signals:
    cosine: np.ndarray    # (Q, R) float32
    phash: np.ndarray     # (Q, R) int16 Hamming distances
    dhash: np.ndarray     # (Q, R) int16
    cosine_rank: np.ndarray  # (Q, R) rank of each reference by cosine (0 = best)


def compute_signals(queries: dict, refs: dict) -> Signals:
    cosine = queries["vectors"] @ refs["vectors"].T
    order = np.argsort(-cosine, axis=1)
    rank = np.empty_like(order)
    rows = np.arange(order.shape[0])[:, None]
    rank[rows, order] = np.arange(order.shape[1])[None, :]
    return Signals(cosine=cosine.astype(np.float32),
                   phash=hamming_matrix(queries["phash"], refs["phash"]),
                   dhash=hamming_matrix(queries["dhash"], refs["dhash"]),
                   cosine_rank=rank)


@dataclass
class Ranked:
    top: np.ndarray          # (Q,) index of best candidate
    score: np.ndarray        # (Q,) fused score of best candidate (-inf if none)
    cosine: np.ndarray       # (Q,) signals of that candidate
    phash: np.ndarray
    dhash: np.ndarray
    true_rank: np.ndarray    # (Q,) rank of the true source by fused score (-1 if n/a)


def rank(signals: Signals, weights: tuple[float, float, float], pool: int,
         phash_t: int, dhash_t: int, true_index: np.ndarray | None = None) -> Ranked:
    wc, wp, wd = weights
    fused = (wc * signals.cosine + wp * (1 - signals.phash / 64) + wd * (1 - signals.dhash / 64))
    candidate = (signals.cosine_rank < pool) | (signals.phash <= phash_t) | (signals.dhash <= dhash_t)
    fused = np.where(candidate, fused, -np.inf)
    top = np.argmax(fused, axis=1)
    rows = np.arange(len(top))
    true_rank = np.full(len(top), -1)
    if true_index is not None:
        valid = true_index >= 0
        true_fused = fused[rows, np.maximum(true_index, 0)]
        ranks = (fused > true_fused[:, None]).sum(axis=1)
        # A true source outside the candidate set can never be returned.
        true_rank = np.where(valid, np.where(np.isfinite(true_fused), ranks, 10**9), -1)
    return Ranked(top=top, score=fused[rows, top], cosine=signals.cosine[rows, top],
                  phash=signals.phash[rows, top], dhash=signals.dhash[rows, top], true_rank=true_rank)


FPR_MODE = {"value": "upper"}


def allowed_false_matches(total: int, target_fpr: float, mode: str | None = None) -> int:
    """Number of negatives allowed above the threshold.

    ``point``: at most ``target_fpr`` of the validation negatives.
    ``upper`` (default): the upper bound of the 95% Wilson interval of the
    false-match rate must stay below the target, which guards against the
    optimism of choosing a threshold in the tail of a few hundred negatives.
    """
    mode = mode or FPR_MODE["value"]
    if mode == "point":
        return int(np.floor(target_fpr * total))
    from evaluation.metrics import wilson
    allowed = 0
    while allowed + 1 <= total and wilson(allowed + 1, total)["high"] <= target_fpr:
        allowed += 1
    return allowed


def threshold_at_fpr(negative_scores: np.ndarray, target_fpr: float) -> float:
    """Smallest threshold t keeping negatives above t within the allowed count."""
    scores = np.sort(negative_scores[np.isfinite(negative_scores)])[::-1]
    total = len(negative_scores)
    if total == 0:
        return float("-inf")
    allowed = allowed_false_matches(total, target_fpr)
    if allowed >= len(scores):
        return float("-inf")
    return float(np.nextafter(scores[allowed], np.inf))


def any_rule(cosine, phash, dhash, cos_t, phash_t, dhash_t) -> np.ndarray:
    """Production 'perceptual support': any one signal passes its threshold."""
    return (cosine >= cos_t) | (phash <= phash_t) | (dhash <= dhash_t)
