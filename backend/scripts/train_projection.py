from __future__ import annotations

import argparse
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch

from evaluation import corpus, features
from evaluation.metrics import wilson
from evaluation.projection import ResidualHead, info_nce, project
from evaluation.scoring import compute_signals, rank, threshold_at_fpr
from evaluation.transforms import TRANSFORMS, apply_transform
from scripts.evaluate_detection import best_weights, evaluate_rule, load
from scripts.prepare_eval_data import choose_transforms

MODEL_NAME = "mediatrust-embedding-projection"


def training_sources(args) -> list[corpus.Source]:
    """Train-split sources of the corpus plus optional extra COCO images never used elsewhere."""
    sources = corpus.read_sources(args.data / "sources.csv")
    train = [s for s in sources if s.split == "train" and s.role != "filler"]
    if args.extra_train:
        used = {Path(s.path).name for s in sources}
        names = [n for n in corpus.list_coco_val2017() if n not in used]
        chosen = random.Random(args.seed + 1).sample(names, min(args.extra_train, len(names)))
        folder = args.data / "raw" / "coco" / "train_extra"
        corpus.download_coco(chosen, folder)
        extra = corpus.build_sources(folder, "coco-val2017")
        known = {s.source_id for s in sources}
        train += [s for s in extra if s.source_id not in known]
    return train


def build_training_features(args, train) -> dict:
    cache = args.data / "features_train.npz"
    if cache.exists() and not args.rebuild:
        data = features.load(cache)
        if set(data["source_ids"].tolist()) >= {s.source_id for s in train}:
            print(f"Empreintes d'entraînement en cache: {cache}")
            return data
    from PIL import Image

    from app.services.vision import create_embedding_service

    folder = args.data / "train_variants"
    paths, owners, kinds = [], [], []
    for source in train:
        paths.append(source.path)
        owners.append(source.source_id)
        kinds.append("original")
        with Image.open(source.path) as image:
            original = image.convert("RGB")
        target = folder / source.source_id
        target.mkdir(parents=True, exist_ok=True)
        for name in choose_transforms(source.source_id, args.variants_per_source, args.seed + 2):
            data, suffix = apply_transform(original, name, args.seed + 2)
            path = target / f"{name}{suffix}"
            path.write_bytes(data)
            paths.append(str(path))
            owners.append(source.source_id)
            kinds.append(name)
    print(f"Entraînement: {len(train)} sources, {len(paths)} images à encoder")
    extractor = create_embedding_service(args.device)
    computed = features.compute(paths, extractor)
    data = {"vectors": computed["vectors"], "ok": computed["ok"], "source_ids": np.array(owners),
            "kinds": np.array(kinds)}
    np.savez_compressed(cache, **data)
    return data


def pairs_by_source(data: dict):
    groups: dict[str, dict] = {}
    for i, (sid, kind, ok) in enumerate(zip(data["source_ids"], data["kinds"], data["ok"])):
        if not ok:
            continue
        entry = groups.setdefault(str(sid), {"original": None, "variants": []})
        if kind == "original":
            entry["original"] = i
        else:
            entry["variants"].append(i)
    return [(g["original"], g["variants"]) for g in groups.values() if g["original"] is not None and g["variants"]]


def evaluate_vectors(index_vectors, query_vectors, ctx, weights_search=True):
    """Same protocol as evaluate_detection: val-calibrated thresholds, frozen on test."""
    index = dict(ctx["index"], vectors=index_vectors)
    queries = dict(ctx["pq"], vectors=query_vectors)
    signals = compute_signals(queries, index)
    masks, true_index, families, target = ctx["masks"], ctx["true_index"], ctx["families"], ctx["target"]
    rows = np.arange(len(true_index))
    top = signals.cosine.argmax(axis=1)
    score = signals.cosine[rows, top]
    correct = top == true_index
    threshold = threshold_at_fpr(score[masks["val_neg"]], target)
    results = {"cosine": evaluate_rule("cosinus", score >= threshold, correct, masks, families,
                                       {"params": {"threshold": round(threshold, 4)}})}
    if weights_search:
        _, weights, fused_t = best_weights(signals, true_index, masks, target, ctx["pool"],
                                           ctx["phash_t"], ctx["dhash_t"])
        ranked = rank(signals, weights, ctx["pool"], ctx["phash_t"], ctx["dhash_t"], true_index)
        results["fused"] = evaluate_rule("score fusionné calibré", ranked.score >= fused_t,
                                         ranked.top == true_index, masks, families,
                                         {"params": {"weights": weights, "threshold": round(fused_t, 4)}})
    return results


def evaluation_context(args):
    from app.core.config import settings

    sources, rows, index, qf = load(args.data)
    labels = np.array([q["label"] for q in rows])
    keep = labels != "exact"
    prow = [q for q, k in zip(rows, keep) if k]
    pq = {k: v[keep] for k, v in qf.items()}
    position = {str(r): i for i, r in enumerate(index["ids"])}
    true_index = np.array([position.get(q["source_id"], -1) if q["label"] == "positive" else -1 for q in prow])
    plabel, psplit = labels[keep], np.array([q["split"] for q in prow])
    family = np.array([q["family"] for q in prow])
    masks = {"val_pos": (plabel == "positive") & (psplit == "val"), "val_neg": (plabel == "negative") & (psplit == "val"),
             "test_pos": (plabel == "positive") & (psplit == "test"),
             "test_neg": (plabel == "negative") & (psplit == "test"), "family": family}
    masks["test_hard"] = np.zeros(len(prow), bool)
    families = sorted({f for f, p in zip(family, plabel) if p == "positive"})
    return {"index": index, "pq": pq, "true_index": true_index, "masks": masks, "families": families,
            "target": args.target_fpr, "pool": settings.embedding_candidate_pool,
            "phash_t": settings.phash_hamming_threshold, "dhash_t": settings.dhash_hamming_threshold}


def val_recall(head, ctx) -> float:
    result = evaluate_vectors(project(head, ctx["index"]["vectors"]), project(head, ctx["pq"]["vectors"]), ctx,
                              weights_search=False)["cosine"]
    return result["recall_val"]["value"] or 0.0


def main():
    parser = argparse.ArgumentParser(description="Entraîne une tête de projection contrastive sur ResNet50 gelé.")
    parser.add_argument("--data", type=Path, default=Path("data/evaluation"))
    parser.add_argument("--out", type=Path, default=Path("models"))
    parser.add_argument("--reports", type=Path, default=Path("reports/evaluation"))
    parser.add_argument("--extra-train", type=int, default=250)
    parser.add_argument("--variants-per-source", type=int, default=10)
    parser.add_argument("--rank", type=int, default=256)
    parser.add_argument("--epochs", type=int, default=150)
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--temperature", type=float, default=0.05)
    parser.add_argument("--target-fpr", type=float, default=0.01)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--seed", type=int, default=6)
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--mlflow", action="store_true")
    args = parser.parse_args()

    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    train = training_sources(args)
    data = build_training_features(args, train)
    pairs = pairs_by_source(data)
    vectors = torch.from_numpy(data["vectors"].astype(np.float32))
    print(f"Paires d'entraînement: {len(pairs)} sources")

    ctx = evaluation_context(args)
    head = ResidualHead(2048, args.rank)
    optimizer = torch.optim.AdamW(head.parameters(), lr=args.lr, weight_decay=args.weight_decay)

    history, best = [], (val_recall(head, ctx), 0, {k: v.clone() for k, v in head.state_dict().items()})
    history.append({"epoch": 0, "loss": None, "val_recall": best[0]})
    print(f"Époque 0 (identique à ResNet50): rappel val {best[0]:.4f}")
    started = time.perf_counter()
    for epoch in range(1, args.epochs + 1):
        head.train()
        order = rng.permutation(len(pairs))
        losses = []
        for start in range(0, len(order), args.batch):
            batch = [pairs[i] for i in order[start:start + args.batch]]
            if len(batch) < 2:
                continue
            anchors = torch.stack([vectors[o if rng.random() < 0.5 else rng.choice(v)] for o, v in batch])
            positives = torch.stack([vectors[rng.choice(v)] for _, v in batch])
            loss = info_nce(head(anchors), head(positives), args.temperature)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            losses.append(float(loss))
        entry = {"epoch": epoch, "loss": float(np.mean(losses))}
        if epoch % 5 == 0 or epoch == args.epochs:
            entry["val_recall"] = val_recall(head, ctx)
            if entry["val_recall"] > best[0]:
                best = (entry["val_recall"], epoch, {k: v.clone() for k, v in head.state_dict().items()})
            print(f"Époque {epoch}: perte {entry['loss']:.4f}, rappel val {entry['val_recall']:.4f}")
        history.append(entry)
    train_s = time.perf_counter() - started
    head.load_state_dict(best[2])

    print("Évaluation finale (protocole identique, test figé)...")
    baseline = evaluate_vectors(ctx["index"]["vectors"], ctx["pq"]["vectors"], ctx)
    trained = evaluate_vectors(project(head, ctx["index"]["vectors"]), project(head, ctx["pq"]["vectors"]), ctx)

    def value(result, key):
        return result[key]["value"] or 0.0

    gain_val = value(trained["fused"], "recall_val") - value(baseline["fused"], "recall_val")
    approved = gain_val >= 0.01 and value(trained["fused"], "fpr_val") <= args.target_fpr
    decision = {
        "approved_for_staging": bool(approved),
        "rule": "promotion si le rappel val du score fusionné gagne au moins 1 point avec FPR val ≤ cible",
        "val_recall_gain": round(gain_val, 4),
        "production_note": "La tête garde 2048 dimensions (colonne et index HNSW compatibles), mais les vecteurs "
                           "changent : tout le registre devra être réencodé avant activation (migration à planifier).",
    }

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    args.out.mkdir(parents=True, exist_ok=True)
    model_path = args.out / f"projection_head_{run_id}.pt"
    torch.save({"state_dict": head.state_dict(), "dim": 2048, "rank": args.rank, "architecture": "residual",
                "base_model": "resnet50-imagenet1k-v2", "best_epoch": best[1]}, model_path)
    report_dir = args.reports / f"training_{run_id}"
    report_dir.mkdir(parents=True, exist_ok=True)
    summary = {"run_id": run_id, "params": {k: str(v) for k, v in vars(args).items()},
               "train_sources": len(pairs), "best_epoch": best[1], "train_seconds": round(train_s, 1),
               "baseline": baseline, "trained": trained, "decision": decision, "history": history,
               "model_path": str(model_path)}
    (report_dir / "training.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax1 = plt.subplots(figsize=(7, 4))
        ax1.plot([h["epoch"] for h in history if h["loss"] is not None],
                 [h["loss"] for h in history if h["loss"] is not None], label="perte InfoNCE")
        ax1.set_xlabel("Époque")
        ax1.set_ylabel("Perte")
        ax2 = ax1.twinx()
        ax2.plot([h["epoch"] for h in history if "val_recall" in h],
                 [h["val_recall"] for h in history if "val_recall" in h], color="tab:orange", marker="o",
                 label="rappel val @1% FPR")
        ax2.set_ylabel("Rappel validation")
        fig.legend(loc="lower right")
        fig.tight_layout()
        fig.savefig(report_dir / "training_curve.png", dpi=130)
        plt.close(fig)
    except ImportError:
        pass

    def pct(e):
        return f"{100 * e['value']:.1f}% [{100 * e['low']:.1f}–{100 * e['high']:.1f}]" if e["value"] is not None else "n/a"
    lines = [f"# Entraînement de la tête résiduelle ({run_id})", "",
             f"Sources d'entraînement: {len(pairs)} (split train + COCO supplémentaires, disjoints de val/test). "
             f"Meilleure époque: {best[1]}. Durée: {train_s:.0f} s sur CPU.", "",
             "| Modèle | Règle | Rappel test | FPR test | Rappel val |", "|---|---|---|---|---|"]
    for label, result in (("ResNet50 gelé (2048)", baseline), (f"ResNet50 + tête résiduelle (rang {args.rank})", trained)):
        for key in ("cosine", "fused"):
            r = result[key]
            lines.append(f"| {label} | {r['rule']} | {pct(r['recall'])} | {pct(r['fpr'])} | {pct(r['recall_val'])} |")
    lines += ["", f"Décision: {'approuvé pour staging' if approved else 'refusé'} "
              f"(gain de rappel val {100 * gain_val:+.1f} points). {decision['production_note']}", "",
              "![courbe](training_curve.png)"]
    (report_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))

    if args.mlflow:
        import os

        import mlflow
        from mlflow import MlflowClient
        if not os.environ.get("MLFLOW_TRACKING_URI"):
            mlflow.set_tracking_uri("sqlite:///mlflow.db")
        mlflow.set_experiment("mediatrust-embedding-training")
        with mlflow.start_run(run_name=f"projection-{run_id}") as run:
            mlflow.log_params({k: v for k, v in vars(args).items() if k not in ("data", "out", "reports")})
            mlflow.log_params({"train_sources": len(pairs), "base_model": "resnet50-imagenet1k-v2"})
            for h in history:
                if h["loss"] is not None:
                    mlflow.log_metric("train_loss", h["loss"], step=h["epoch"])
                if "val_recall" in h:
                    mlflow.log_metric("val_recall_at_1pct_fpr", h["val_recall"], step=h["epoch"])
            for tag, result in (("baseline", baseline), ("trained", trained)):
                for key in ("cosine", "fused"):
                    for metric in ("recall", "fpr", "recall_val"):
                        if result[key][metric]["value"] is not None:
                            mlflow.log_metric(f"{tag}_{key}_{metric}", result[key][metric]["value"])
            mlflow.set_tags({"promotion_decision": "approved" if approved else "rejected",
                             "decision_rule": decision["rule"]})
            mlflow.log_artifacts(str(report_dir))
            info = mlflow.pytorch.log_model(head, name="model", registered_model_name=MODEL_NAME,
                                            input_example=np.zeros((1, 2048), dtype=np.float32))
            client = MlflowClient()
            version = info.registered_model_version
            client.set_registered_model_alias(MODEL_NAME, "candidate", version)
            if approved:
                client.set_registered_model_alias(MODEL_NAME, "staging", version)
            client.set_model_version_tag(MODEL_NAME, version, "promotion_decision",
                                         "approved" if approved else "rejected")
            print(f"MLflow: run {run.info.run_id}, modèle {MODEL_NAME} v{version}")


if __name__ == "__main__":
    main()
