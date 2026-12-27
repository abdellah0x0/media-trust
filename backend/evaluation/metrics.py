from __future__ import annotations

import math

import numpy as np


def wilson(successes: int, total: int, z: float = 1.96) -> dict:
    """Proportion with a 95% Wilson score interval (robust for small counts)."""
    if total == 0:
        return {"value": None, "low": None, "high": None, "n": 0, "k": 0}
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return {"value": round(p, 4), "low": round(max(0.0, centre - half), 4),
            "high": round(min(1.0, centre + half), 4), "n": int(total), "k": int(successes)}


def roc_points(pos_scores: np.ndarray, pos_correct: np.ndarray, neg_scores: np.ndarray,
               max_points: int = 400) -> dict:
    """Recall (correct top-1 above t) and FPR (negatives above t) across thresholds."""
    finite = np.concatenate([pos_scores[np.isfinite(pos_scores)], neg_scores[np.isfinite(neg_scores)]])
    if finite.size == 0:
        return {"threshold": [], "recall": [], "fpr": [], "precision": []}
    thresholds = np.unique(np.quantile(finite, np.linspace(0, 1, max_points)))
    recall, fpr, precision = [], [], []
    for t in thresholds:
        tp = int(((pos_scores >= t) & pos_correct).sum())
        wrong = int(((pos_scores >= t) & ~pos_correct).sum())
        fp = int((neg_scores >= t).sum())
        recall.append(tp / max(1, len(pos_scores)))
        fpr.append(fp / max(1, len(neg_scores)))
        precision.append(tp / max(1, tp + fp + wrong))
    return {"threshold": thresholds.tolist(), "recall": recall, "fpr": fpr, "precision": precision}


def recall_at_fpr_curve(curve: dict, target: float) -> float | None:
    best = None
    for r, f in zip(curve["recall"], curve["fpr"]):
        if f <= target and (best is None or r > best):
            best = r
    return best


def auc(x: list[float], y: list[float]) -> float | None:
    if len(x) < 2:
        return None
    order = np.argsort(x)
    return float(np.trapz(np.asarray(y)[order], np.asarray(x)[order]))
