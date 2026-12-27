from __future__ import annotations

import argparse
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from app.core.config import settings
from evaluation import corpus, features
from evaluation.metrics import auc, recall_at_fpr_curve, roc_points, wilson
from evaluation.scoring import FPR_MODE, allowed_false_matches, any_rule, compute_signals, rank, threshold_at_fpr

PRODUCTION_WEIGHTS = (0.70, 0.15, 0.15)


# --------------------------------------------------------------------------- data
def load(data: Path):
    sources = {s.source_id: s for s in corpus.read_sources(data / "sources.csv")}
    with (data / "queries.csv").open(encoding="utf-8") as stream:
        queries = list(csv.DictReader(stream))
    index = features.load(data / "features_index.npz")
    query_features = features.load(data / "features_queries.npz")

    keep = index["ok"]
    index = {k: (v[keep] if isinstance(v, np.ndarray) and len(v) == len(keep) else v) for k, v in index.items()}
    position = {qid: i for i, qid in enumerate(query_features["ids"])}
    rows = [q for q in queries if q["query_id"] in position and query_features["ok"][position[q["query_id"]]]]
    order = np.array([position[q["query_id"]] for q in rows])
    qf = {k: query_features[k][order] for k in ("sha256", "phash", "dhash", "vectors", "hash_ms", "embed_ms")}
    return sources, rows, index, qf


# ------------------------------------------------------------------ rule helpers
def evaluate_rule(name, detected, correct, masks, families, extra=None):
    """Recall/FPR summary for a boolean decision on the test split."""
    pos, neg, hard = masks["test_pos"], masks["test_neg"], masks["test_hard"]
    tp = detected & correct
    wrong = detected & ~correct
    result = {
        "rule": name,
        "recall": wilson(int(tp[pos].sum()), int(pos.sum())),
        "wrong_source_rate": wilson(int(wrong[pos].sum()), int(pos.sum())),
        "fpr": wilson(int(detected[neg].sum()), int(neg.sum())),
        "fpr_hard_negatives": wilson(int(detected[hard].sum()), int(hard.sum())),
        "recall_val": wilson(int(tp[masks["val_pos"]].sum()), int(masks["val_pos"].sum())),
        "fpr_val": wilson(int(detected[masks["val_neg"]].sum()), int(masks["val_neg"].sum())),
        "per_family": {},
    }
    for family in families:
        fam = pos & (masks["family"] == family)
        if fam.any():
            result["per_family"][family] = wilson(int(tp[fam].sum()), int(fam.sum()))
    if extra:
        result.update(extra)
    return result


def calibrate_score(score, correct, masks, target):
    threshold = threshold_at_fpr(score[masks["val_neg"]], target)
    return threshold, score >= threshold


def best_weights(signals, true_index, masks, target, pool, phash_t, dhash_t, step=0.05):
    best = None
    grid = np.round(np.arange(0, 1 + 1e-9, step), 4)
    for wc in grid:
        for wp in grid:
            wd = round(1 - wc - wp, 4)
            if wd < -1e-9:
                continue
            ranked = rank(signals, (wc, wp, wd), pool, phash_t, dhash_t, true_index)
            correct = ranked.top == true_index
            threshold = threshold_at_fpr(ranked.score[masks["val_neg"]], target)
            recall = float(((ranked.score >= threshold) & correct)[masks["val_pos"]].mean())
            if best is None or recall > best[0] + 1e-12:
                best = (recall, (float(wc), float(wp), float(wd)), threshold)
    return best


def best_any_rule(cosine, phash, dhash, correct, masks, target):
    """Grid search of the production rule's three thresholds on val."""
    neg, pos = masks["val_neg"], masks["val_pos"]
    allowed = allowed_false_matches(int(neg.sum()), target)
    best = None
    for p_t in range(0, 25):
        for d_t in range(0, 25):
            hash_pass = (phash <= p_t) | (dhash <= d_t)
            for c_t in np.round(np.arange(0.50, 1.0001, 0.01), 2):
                detected = hash_pass | (cosine >= c_t)
                if detected[neg].sum() > allowed:
                    continue
                recall = float((detected & correct)[pos].mean())
                if best is None or recall > best[0] + 1e-12:
                    best = (recall, (float(c_t), int(p_t), int(d_t)))
                break  # smallest admissible cosine threshold is the best for this (p_t, d_t)
    return best


# ---------------------------------------------------------------------- SSIM
class SsimCache:
    def __init__(self, path: Path):
        self.path = path
        self.values = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def get(self, query_path: str, query_id: str, ref_path: str, ref_id: str) -> float:
        key = f"v2|{query_id}|{ref_id}"  # v2: comparison tries the mirrored image
        if key not in self.values:
            from app.services.comparison import compare_images
            try:
                self.values[key] = compare_images(Path(ref_path).read_bytes(), Path(query_path).read_bytes())["ssim"]
            except Exception:
                self.values[key] = 0.0
        return self.values[key]

    def save(self):
        self.path.write_text(json.dumps(self.values), encoding="utf-8")


def calibrate_with_ssim(score, ssim, correct, masks, target, margin):
    """Score threshold from validation, then the strictest SSIM guard costing at most ``margin`` recall.

    The embedding is semantic: two different photos of the same kind of scene
    can score high (perceptual collisions). SSIM after alignment checks the
    specific image. Such collisions are rare, so a validation split may contain
    none and could not justify the guard by itself; the rule therefore buys
    the strictest SSIM threshold whose validation recall loss stays within
    ``margin`` (fixed before looking at the test split).
    """
    threshold = threshold_at_fpr(score[masks["val_neg"]], target)
    base = float(((score >= threshold) & correct)[masks["val_pos"]].mean())
    chosen = None
    for ssim_t in [round(x, 2) for x in np.arange(0.20, 0.951, 0.05)]:
        detected = (score >= threshold) & (ssim >= ssim_t)
        if detected[masks["val_neg"]].sum() > allowed_false_matches(int(masks["val_neg"].sum()), target):
            continue
        recall = float((detected & correct)[masks["val_pos"]].mean())
        if recall >= base - margin:
            chosen = (recall, ssim_t, threshold)
    return chosen or (base, None, threshold)


# --------------------------------------------------------------------- plots
def plots(out: Path, curves: dict, rules: list[dict], families: list[str], ssim_data=None):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib absent: graphiques ignorés")
        return []
    files = []
    fig, ax = plt.subplots(figsize=(7, 5))
    for name, curve in curves.items():
        ax.plot(np.maximum(curve["fpr"], 1e-4), curve["recall"], label=name)
    ax.axvline(0.01, color="grey", linestyle="--", linewidth=1)
    ax.set_xscale("log")
    ax.set_xlabel("Taux de fausses correspondances (test, échelle log)")
    ax.set_ylabel("Rappel des copies transformées (top-1 correct)")
    ax.set_title("Courbes rappel / fausses correspondances (test)")
    ax.legend(fontsize=8)
    ax.grid(alpha=.3)
    fig.tight_layout()
    fig.savefig(out / "roc_test.png", dpi=130)
    files.append("roc_test.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 5))
    for name, curve in curves.items():
        ax.plot(curve["recall"], curve["precision"], label=name)
    ax.set_xlabel("Rappel")
    ax.set_ylabel("Précision")
    ax.set_title("Courbes précision-rappel (test)")
    ax.legend(fontsize=8)
    ax.grid(alpha=.3)
    fig.tight_layout()
    fig.savefig(out / "pr_test.png", dpi=130)
    files.append("pr_test.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 5))
    width = 0.8 / max(1, len(rules))
    x = np.arange(len(families))
    for i, rule in enumerate(rules):
        values = [(rule["per_family"].get(f) or {}).get("value") or 0 for f in families]
        ax.bar(x + i * width, values, width, label=rule["rule"])
    ax.set_xticks(x + width * (len(rules) - 1) / 2, families, rotation=30, ha="right")
    ax.axhline(0.9, color="grey", linestyle="--", linewidth=1)
    ax.set_ylim(0, 1.02)
    ax.set_ylabel("Rappel (test)")
    ax.set_title("Rappel par famille de transformation au seuil calibré")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "recall_per_family.png", dpi=130)
    files.append("recall_per_family.png")
    plt.close(fig)

    if ssim_data is not None:
        pos, neg = ssim_data
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.hist(pos, bins=40, alpha=.6, label="copies transformées", density=True)
        ax.hist(neg, bins=40, alpha=.6, label="négatifs", density=True)
        ax.set_xlabel("SSIM après alignement (candidat top-1)")
        ax.legend()
        fig.tight_layout()
        fig.savefig(out / "ssim_hist.png", dpi=130)
        files.append("ssim_hist.png")
        plt.close(fig)
    return files


# ---------------------------------------------------------------------- report
def pct(entry):
    if not entry or entry.get("value") is None:
        return "n/a"
    return f"{100 * entry['value']:.1f}% [{100 * entry['low']:.1f}–{100 * entry['high']:.1f}] (n={entry['n']})"


def write_report(out: Path, metrics: dict, images: list[str]):
    lines = [
        "# Résultats de l'évaluation de la détection de copies",
        "",
        f"Exécution `{metrics['run_id']}` — généré automatiquement par `scripts/evaluate_detection.py`. "
        "Tous les chiffres ci-dessous sont mesurés; intervalles de Wilson à 95%.",
        "",
        "## Protocole",
        "",
        f"- Corpus: {metrics['data']['index_size']} images dans l'index, "
        f"{metrics['data']['queries']} requêtes valides (découpage par image source).",
        f"- Validation: {metrics['data']['val_pos']} copies / {metrics['data']['val_neg']} négatifs. "
        f"Test: {metrics['data']['test_pos']} copies / {metrics['data']['test_neg']} négatifs "
        f"(dont {metrics['data']['test_hard']} négatifs difficiles).",
        f"- Objectif: rappel > 90% à un taux de fausses correspondances ≤ {100 * metrics['target_fpr']:.1f}%.",
        f"- Choix des seuils: mode `{metrics['fpr_mode']}` (upper = borne haute de Wilson à 95% sous la cible "
        "sur validation).",
        "- Seuils et poids choisis sur validation uniquement, puis figés pour le test.",
        "",
        "## Résultats sur le test (seuils figés)",
        "",
        "| Règle | Paramètres | Rappel | Fausses corresp. | Négatifs difficiles | Mauvaise source |",
        "|---|---|---|---|---|---|",
    ]
    for rule in metrics["rules"]:
        lines.append(f"| {rule['rule']} | `{json.dumps(rule.get('params', {}), ensure_ascii=False)}` | "
                     f"{pct(rule['recall'])} | {pct(rule['fpr'])} | {pct(rule['fpr_hard_negatives'])} | "
                     f"{pct(rule['wrong_source_rate'])} |")
    families = sorted({f for rule in metrics["rules"] for f in rule["per_family"]})
    lines += ["", "## Rappel par famille de transformation (test)", "",
              "| Famille | " + " | ".join(r["rule"] for r in metrics["rules"]) + " |",
              "|---|" + "---|" * len(metrics["rules"])]
    for family in families:
        lines.append(f"| {family} | " + " | ".join(pct(r["per_family"].get(family)) for r in metrics["rules"]) + " |")

    lines += ["", "## Recherche sans seuil (rang du vrai original, test)", ""]
    for name, value in metrics["retrieval"].items():
        lines.append(f"- {name}: {pct(value)}")
    lines += ["", "## Copies exactes (SHA-256)", "", f"- Correspondance exacte: {pct(metrics['exact'])}"]
    if metrics.get("verdicts"):
        lines += ["", "## Verdicts de bout en bout (test)", "",
                  "Hypothèse: signatures, fichiers et registre valides (vérifiés séparément par les tests de phase 4).", ""]
        for name, value in metrics["verdicts"].items():
            lines.append(f"- {name}: {pct(value)}")
    lines += ["", "## Latence (CPU de la machine d'évaluation)", ""]
    for name, value in metrics["latency_ms"].items():
        lines.append(f"- {name}: p50 {value['p50']:.1f} ms, p95 {value['p95']:.1f} ms")
    lines += ["", "## Calibration recommandée", "", "```env", metrics["calibration_env"].strip(), "```", ""]
    lines += ["## Limites", "",
              "- Résultats valables pour ce corpus et cet index; le taux de fausses correspondances augmente "
              "avec la taille de l'index, à remesurer sur un index de taille réaliste.",
              "- Les négatifs difficiles sont extraits par similarité d'embedding avec l'index; ce ne sont pas "
              "des attaques adverses (collision perceptuelle volontaire).",
              "- Le verdict de bout en bout suppose des preuves cryptographiques valides.",
              "- Un intervalle large signale un effectif insuffisant: augmenter le corpus avant de conclure.",
              ""]
    for image in images:
        lines.append(f"![{image}]({image})")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------ main
def main():
    parser = argparse.ArgumentParser(description="Calibre sur validation puis évalue sur le test figé.")
    parser.add_argument("--data", type=Path, default=Path("data/evaluation"))
    parser.add_argument("--out", type=Path, default=Path("reports/evaluation"))
    parser.add_argument("--target-fpr", type=float, default=0.01)
    parser.add_argument("--ssim-margin", type=float, default=0.02,
                        help="Perte de rappel val maximale acceptée pour le garde-fou SSIM (collisions)")
    parser.add_argument("--fpr-mode", choices=["upper", "point"], default="upper",
                        help="upper: borne haute de Wilson ≤ cible sur validation (prudent); point: proportion ≤ cible")
    parser.add_argument("--hard-quantile", type=float, default=0.75,
                        help="Les distracteurs au-dessus de ce quantile de similarité à l'index sont 'difficiles'")
    parser.add_argument("--ssim", action="store_true", help="Évaluer aussi l'étape SSIM et les verdicts")
    parser.add_argument("--mlflow", action="store_true", help="Journaliser l'exécution dans MLflow")
    args = parser.parse_args()
    FPR_MODE["value"] = args.fpr_mode

    pool = settings.embedding_candidate_pool
    current = {"cosine": settings.embedding_similarity_threshold, "phash": settings.phash_hamming_threshold,
               "dhash": settings.dhash_hamming_threshold, "ssim": settings.ssim_transformed_threshold}

    sources, rows, index, qf = load(args.data)
    ref_ids = [str(x) for x in index["ids"]]
    ref_position = {rid: i for i, rid in enumerate(ref_ids)}
    labels = np.array([q["label"] for q in rows])
    split = np.array([q["split"] for q in rows])

    # Exact copies are decided by SHA-256 alone.
    exact = labels == "exact"
    index_sha = set(index["sha256"].tolist())
    exact_hits = np.array([sha in index_sha for sha in qf["sha256"]])
    exact_metric = wilson(int(exact_hits[exact & (split == "test")].sum()), int((exact & (split == "test")).sum()))

    perceptual = ~exact
    prow = [q for q, keep in zip(rows, perceptual) if keep]
    pq = {k: v[perceptual] for k, v in qf.items()}
    true_index = np.array([ref_position.get(q["source_id"], -1) if q["label"] == "positive" else -1 for q in prow])
    plabel = labels[perceptual]
    psplit = split[perceptual]
    family = np.array([q["family"] for q in prow])
    if ((plabel == "positive") & (true_index < 0)).any():
        raise SystemExit("Des copies positives n'ont pas leur original dans l'index: relancer compute_eval_features.")

    signals = compute_signals(pq, index)
    t0 = time.perf_counter()
    production = rank(signals, PRODUCTION_WEIGHTS, pool, current["phash"], current["dhash"], true_index)
    search_ms = (time.perf_counter() - t0) * 1000 / max(1, len(prow))

    # Hard negatives: distractor sources whose untouched file is closest to the index.
    distractor_max_cos = {}
    for i, q in enumerate(prow):
        if q["label"] == "negative" and q["family"] == "original":
            distractor_max_cos[q["source_id"]] = float(signals.cosine[i].max())
    cut = float(np.quantile(list(distractor_max_cos.values()), args.hard_quantile)) if distractor_max_cos else 1.0
    hard = np.array([q["label"] == "negative" and distractor_max_cos.get(q["source_id"], 0) >= cut for q in prow])

    masks = {
        "val_pos": (plabel == "positive") & (psplit == "val"), "val_neg": (plabel == "negative") & (psplit == "val"),
        "test_pos": (plabel == "positive") & (psplit == "test"), "test_neg": (plabel == "negative") & (psplit == "test"),
        "family": family,
    }
    masks["test_hard"] = masks["test_neg"] & hard
    for key in ("val_pos", "val_neg", "test_pos", "test_neg"):
        if not masks[key].any():
            raise SystemExit(f"Ensemble vide: {key}. Augmenter le corpus ou vérifier --splits.")
    families = sorted({f for f, p in zip(family, plabel) if p == "positive"})
    target = args.target_fpr
    rules, curves = [], {}
    rows_idx = np.arange(len(prow))

    # Single-signal rules (each with its own best candidate).
    cos_top = signals.cosine.argmax(axis=1)
    cos_score = signals.cosine[rows_idx, cos_top]
    p_top = signals.phash.argmin(axis=1)
    p_score = -signals.phash[rows_idx, p_top].astype(float)
    d_top = signals.dhash.argmin(axis=1)
    d_score = -signals.dhash[rows_idx, d_top].astype(float)
    single = {"cosinus seul": (cos_score, cos_top == true_index),
              "pHash seul": (p_score, p_top == true_index),
              "dHash seul": (d_score, d_top == true_index),
              "score fusionné (poids actuels)": (production.score, production.top == true_index)}
    for name, (score, correct) in single.items():
        threshold, detected = calibrate_score(score, correct, masks, target)
        shown = -threshold if name in ("pHash seul", "dHash seul") else threshold
        key = "max_hamming" if name in ("pHash seul", "dHash seul") else "threshold"
        shown = int(np.floor(shown)) if key == "max_hamming" else round(float(shown), 4)
        rules.append(evaluate_rule(name, detected, correct, masks, families, {"params": {key: shown}}))
        curves[name] = roc_points(score[masks["test_pos"]], correct[masks["test_pos"]], score[masks["test_neg"]])

    # Calibrated fusion weights.
    print("Recherche des poids de fusion sur validation...")
    _, weights, fused_t = best_weights(signals, true_index, masks, target, pool, current["phash"], current["dhash"])
    calibrated = rank(signals, weights, pool, current["phash"], current["dhash"], true_index)
    cal_correct = calibrated.top == true_index
    rules.append(evaluate_rule("score fusionné (poids calibrés)", calibrated.score >= fused_t, cal_correct, masks,
                               families, {"params": {"weights": weights, "threshold": round(fused_t, 4)}}))
    curves["score fusionné (poids calibrés)"] = roc_points(calibrated.score[masks["test_pos"]],
                                                           cal_correct[masks["test_pos"]],
                                                           calibrated.score[masks["test_neg"]])

    # Production "any signal" rule: current thresholds, then calibrated ones.
    prod_correct = production.top == true_index
    current_any = any_rule(production.cosine, production.phash, production.dhash,
                           current["cosine"], current["phash"], current["dhash"])
    rules.append(evaluate_rule("règle actuelle (un signal suffit)", current_any, prod_correct, masks, families,
                               {"params": {"cosine": current["cosine"], "phash": current["phash"],
                                           "dhash": current["dhash"]}}))
    print("Recherche des seuils de la règle « un signal suffit » sur validation...")
    any_best = best_any_rule(production.cosine, production.phash, production.dhash, prod_correct, masks, target)
    if any_best:
        c_t, p_t, d_t = any_best[1]
        detected = any_rule(production.cosine, production.phash, production.dhash, c_t, p_t, d_t)
        rules.append(evaluate_rule("règle « un signal » (seuils calibrés)", detected, prod_correct, masks, families,
                                   {"params": {"cosine": c_t, "phash": p_t, "dhash": d_t}}))

    # Retrieval without thresholds.
    tp = masks["test_pos"]
    retrieval = {
        "recall@1 (score fusionné actuel)": wilson(int((production.true_rank[tp] == 0).sum()), int(tp.sum())),
        "recall@5 (score fusionné actuel)": wilson(int((production.true_rank[tp] < 5).sum()), int(tp.sum())),
        "recall@1 (cosinus seul)": wilson(int((cos_top[tp] == true_index[tp]).sum()), int(tp.sum())),
    }

    # Best rule on validation drives the recommendation.
    candidates = [r for r in rules if r["rule"] in ("score fusionné (poids calibrés)",
                                                     "règle « un signal » (seuils calibrés)")]
    recommended = max(candidates, key=lambda r: r["recall_val"]["value"] or 0)

    verdicts = {}
    ssim_hist = None
    ssim_params = {}
    if args.ssim:
        print("Calcul du SSIM après alignement pour les candidats top-1 (mis en cache)...")
        cache = SsimCache(args.data / "ssim_cache.json")
        ssim = np.zeros(len(prow))
        evaluated = masks["val_pos"] | masks["val_neg"] | masks["test_pos"] | masks["test_neg"]
        for n, i in enumerate(np.flatnonzero(evaluated), 1):
            ref_id = ref_ids[calibrated.top[i]]
            ssim[i] = cache.get(prow[i]["path"], prow[i]["query_id"], sources[ref_id].path, ref_id)
            if n % 200 == 0:
                cache.save()
                print(f"  SSIM {n}/{int(evaluated.sum())}")
        cache.save()
        ssim_hist = (ssim[masks["test_pos"] & cal_correct], ssim[masks["test_neg"]])

        # Production verdict today: any-rule (current thresholds) AND SSIM >= current.
        prod_ssim = np.array([
            cache.get(prow[i]["path"], prow[i]["query_id"], sources[ref_ids[production.top[i]]].path,
                      ref_ids[production.top[i]]) if evaluated[i] else 0.0 for i in range(len(prow))])
        cache.save()
        prod_verdict = current_any & (prod_ssim >= current["ssim"])
        rules.append(evaluate_rule("verdict actuel (règle actuelle + SSIM)", prod_verdict, prod_correct, masks,
                                   families, {"params": {**current}}))
        recall, ssim_t, joint_t = calibrate_with_ssim(calibrated.score, ssim, cal_correct, masks, target,
                                                      args.ssim_margin)
        visual = np.ones(len(prow), bool) if ssim_t is None else ssim >= ssim_t
        cal_verdict = (calibrated.score >= joint_t) & visual
        rules.append(evaluate_rule("verdict calibré (score fusionné + SSIM)", cal_verdict, cal_correct, masks,
                                   families, {"params": {"weights": weights, "threshold": round(joint_t, 4),
                                                         "ssim": ssim_t}}))
        ssim_params = {"ssim": ssim_t, "joint_threshold": joint_t}

        # End-to-end verdict correctness on test scenarios.
        test_exact = exact & (split == "test")
        verdicts = {
            "copie fidèle → AUTHENTIC": exact_metric,
            "copie transformée → TRANSFORMED_COPY (verdict actuel)":
                wilson(int((prod_verdict & prod_correct)[tp].sum()), int(tp.sum())),
            "copie transformée → TRANSFORMED_COPY (verdict calibré)":
                wilson(int((cal_verdict & cal_correct)[tp].sum()), int(tp.sum())),
            "contenu inconnu → UNKNOWN (verdict actuel)":
                wilson(int((~prod_verdict)[masks["test_neg"]].sum()), int(masks["test_neg"].sum())),
            "contenu inconnu → UNKNOWN (verdict calibré)":
                wilson(int((~cal_verdict)[masks["test_neg"]].sum()), int(masks["test_neg"].sum())),
        }
        total = int(test_exact.sum() + tp.sum() + masks["test_neg"].sum())
        for tag, verdict, correct in (("actuel", prod_verdict, prod_correct), ("calibré", cal_verdict, cal_correct)):
            good = int(exact_hits[test_exact].sum() + (verdict & correct)[tp].sum()
                       + (~verdict)[masks["test_neg"]].sum())
            verdicts[f"taux global de verdicts corrects ({tag})"] = wilson(good, total)

    # Recommended configuration (.env values usable by the API).
    if ssim_params:
        w, threshold, ssim_t = weights, ssim_params["joint_threshold"], ssim_params["ssim"]
        rule_name = "fused"
    elif recommended["rule"].startswith("score fusionné"):
        w, threshold, ssim_t, rule_name = weights, fused_t, None, "fused"
    else:
        w, threshold, ssim_t, rule_name = PRODUCTION_WEIGHTS, None, None, "any"
    env = [f"# Calibration détection de copies — exécution {datetime.now(timezone.utc):%Y-%m-%dT%H:%MZ}",
           f"PERCEPTUAL_RULE={rule_name}",
           f"FUSION_WEIGHT_COSINE={w[0]}", f"FUSION_WEIGHT_PHASH={w[1]}", f"FUSION_WEIGHT_DHASH={w[2]}"]
    if rule_name == "fused":
        env.append(f"FUSED_SCORE_THRESHOLD={round(threshold, 4)}")
    elif any_best:
        env += [f"EMBEDDING_SIMILARITY_THRESHOLD={any_best[1][0]}", f"PHASH_HAMMING_THRESHOLD={any_best[1][1]}",
                f"DHASH_HAMMING_THRESHOLD={any_best[1][2]}"]
    if ssim_t is not None:
        env.append(f"SSIM_TRANSFORMED_THRESHOLD={ssim_t}")
    env.append("THRESHOLDS_CALIBRATED=true")
    calibration_env = "\n".join(env) + "\n"

    latency = {}
    for name, values in (("empreintes SHA/pHash/dHash par image", qf["hash_ms"]),
                         ("embedding ResNet50 par image", qf["embed_ms"])):
        latency[name] = {"p50": float(np.percentile(values, 50)), "p95": float(np.percentile(values, 95))}
    latency["recherche en mémoire par requête (numpy, index de cette taille)"] = {"p50": search_ms, "p95": search_ms}

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = args.out / run_id
    out.mkdir(parents=True, exist_ok=True)
    metrics = {
        "run_id": run_id, "target_fpr": target, "fpr_mode": args.fpr_mode, "current_config": current, "candidate_pool": pool,
        "data": {"index_size": len(ref_ids), "queries": len(rows),
                 "val_pos": int(masks["val_pos"].sum()), "val_neg": int(masks["val_neg"].sum()),
                 "test_pos": int(masks["test_pos"].sum()), "test_neg": int(masks["test_neg"].sum()),
                 "test_hard": int(masks["test_hard"].sum()), "hard_cosine_cut": cut},
        "rules": rules, "retrieval": retrieval, "exact": exact_metric, "verdicts": verdicts,
        "latency_ms": latency, "recommended_rule": recommended["rule"], "calibration_env": calibration_env,
        "auc_test": {name: auc(c["fpr"], c["recall"]) for name, c in curves.items()},
        "recall_at_target_fpr_test_oracle": {name: recall_at_fpr_curve(c, target) for name, c in curves.items()},
    }
    images = plots(out, curves, [r for r in rules if r["rule"] in (
        "cosinus seul", "score fusionné (poids actuels)", "score fusionné (poids calibrés)",
        "règle actuelle (un signal suffit)")], families, ssim_hist)
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "curves_test.json").write_text(json.dumps(curves), encoding="utf-8")
    (out / "calibration.env").write_text(calibration_env, encoding="utf-8")
    write_report(out, metrics, images)
    print(f"Rapport: {out / 'report.md'}")
    for rule in rules:
        print(f"- {rule['rule']}: rappel {pct(rule['recall'])}, FPR {pct(rule['fpr'])}")

    if args.mlflow:
        import os

        import mlflow
        if not os.environ.get("MLFLOW_TRACKING_URI"):
            mlflow.set_tracking_uri("sqlite:///mlflow.db")  # file store is deprecated
        mlflow.set_experiment("mediatrust-copy-detection")
        with mlflow.start_run(run_name=run_id):
            mlflow.log_params({"target_fpr": target, "index_size": len(ref_ids), "weights": str(weights),
                               "model": "resnet50-imagenet1k-v2", **{f"current_{k}": v for k, v in current.items()}})
            for rule in rules:
                slug = "".join(ch if ch.isalnum() else "_" for ch in rule["rule"])[:60]
                if rule["recall"]["value"] is not None:
                    mlflow.log_metric(f"{slug}__recall", rule["recall"]["value"])
                if rule["fpr"]["value"] is not None:
                    mlflow.log_metric(f"{slug}__fpr", rule["fpr"]["value"])
            mlflow.log_artifacts(str(out))
        print("Exécution journalisée dans MLflow.")


if __name__ == "__main__":
    main()
