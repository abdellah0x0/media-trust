from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path

from PIL import Image

from evaluation import corpus
from evaluation.transforms import FAMILIES, NEGATIVE_TRANSFORMS, TRANSFORMS, apply_transform

QUERY_FIELDS = ["query_id", "path", "split", "label", "family", "transform", "source_id"]


def choose_transforms(source_id: str, per_source: int, seed: int) -> list[str]:
    """All transforms, or a seeded sample that still covers every family."""
    if per_source <= 0 or per_source >= len(TRANSFORMS):
        return [t.name for t in TRANSFORMS]
    rng = random.Random(f"{seed}:{source_id}:choice")
    chosen = [rng.choice([t.name for t in TRANSFORMS if t.family == family]) for family in FAMILIES]
    rest = [t.name for t in TRANSFORMS if t.name not in chosen]
    rng.shuffle(rest)
    return chosen + rest[:max(0, per_source - len(chosen))]


def main():
    parser = argparse.ArgumentParser(description="Construit le corpus d'évaluation et ses copies transformées.")
    parser.add_argument("--out", type=Path, default=Path("data/evaluation"))
    parser.add_argument("--images", type=Path, help="Dossier local d'images sources (droits d'usage connus)")
    parser.add_argument("--coco", type=int, default=0, help="Nombre d'images COCO val2017 à échantillonner")
    parser.add_argument("--coco-filler", type=int, default=0, help="Images COCO supplémentaires ajoutées seulement à l'index")
    parser.add_argument("--seed", type=int, default=6)
    parser.add_argument("--ratios", default="0.2,0.4,0.4", help="Proportions train,val,test par image source")
    parser.add_argument("--distractor-ratio", type=float, default=0.5)
    parser.add_argument("--splits", default="val,test", help="Splits pour lesquels générer les requêtes")
    parser.add_argument("--transforms-per-source", type=int, default=0, help="0 = toutes les transformations")
    args = parser.parse_args()

    ratios = tuple(float(x) for x in args.ratios.split(","))
    if len(ratios) != 3 or abs(sum(ratios) - 1) > 1e-6:
        parser.error("--ratios doit contenir trois proportions dont la somme vaut 1")
    splits = set(args.splits.split(","))
    out = args.out.resolve()
    sources: list[corpus.Source] = []

    if args.coco or args.coco_filler:
        raw = out / "raw" / "coco"
        print("Liste des images COCO val2017 (lecture du répertoire central de l'archive)...")
        picked = corpus.sample_coco(args.coco + args.coco_filler, args.seed)
        corpus.download_coco(picked[:args.coco], raw / "main")
        corpus.download_coco(picked[args.coco:], raw / "filler")
        sources += corpus.build_sources(raw / "main", "coco-val2017", ratios, args.distractor_ratio)
        for source in corpus.build_sources(raw / "filler", "coco-val2017", ratios, args.distractor_ratio):
            source.role = "filler"
            sources.append(source)
    if args.images:
        if not args.images.is_dir():
            parser.error("--images doit être un dossier existant")
        sources += corpus.build_sources(args.images, "local", ratios, args.distractor_ratio)
    if not sources:
        parser.error("Aucune source: utilisez --images et/ou --coco")

    # Drop duplicates across origins (same bytes => same source id).
    unique = {}
    for source in sources:
        unique.setdefault(source.source_id, source)
    sources = list(unique.values())
    corpus.write_sources(sources, out / "sources.csv")

    variants_dir = out / "variants"
    queries = []
    for source in sources:
        if source.split not in splits or source.role == "filler":
            continue
        with Image.open(source.path) as image:
            original = image.convert("RGB")
        if source.role == "reference":
            queries.append({"query_id": f"{source.source_id}__exact", "path": source.path, "split": source.split,
                            "label": "exact", "family": "exact", "transform": "none", "source_id": source.source_id})
            names = choose_transforms(source.source_id, args.transforms_per_source, args.seed)
            label = "positive"
        else:
            queries.append({"query_id": f"{source.source_id}__original", "path": source.path, "split": source.split,
                            "label": "negative", "family": "original", "transform": "none",
                            "source_id": source.source_id})
            names = NEGATIVE_TRANSFORMS
            label = "negative"
        folder = variants_dir / source.source_id
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            data, suffix = apply_transform(original, name, args.seed)
            path = folder / f"{name}{suffix}"
            path.write_bytes(data)
            family = next(t.family for t in TRANSFORMS if t.name == name)
            queries.append({"query_id": f"{source.source_id}__{name}", "path": str(path), "split": source.split,
                            "label": label, "family": family, "transform": name, "source_id": source.source_id})

    with (out / "queries.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=QUERY_FIELDS)
        writer.writeheader()
        writer.writerows(queries)

    summary = {
        "params": vars(args) | {"out": str(out), "images": str(args.images) if args.images else None},
        "sources_by_role": Counter(s.role for s in sources),
        "sources_by_split_role": Counter(f"{s.split}/{s.role}" for s in sources),
        "queries_by_split_label": Counter(f"{q['split']}/{q['label']}" for q in queries),
        "queries_by_family": Counter(q["family"] for q in queries),
        "transforms": [{"name": t.name, "family": t.family} for t in TRANSFORMS],
        "licence_note": "COCO: images Flickr sous licences Creative Commons variées (voir annotations COCO). "
                        "Usage limité à l'évaluation; vérifier chaque licence avant toute diffusion.",
    }
    (out / "corpus_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str),
                                             encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("sources_by_split_role", "queries_by_split_label")},
                     indent=2, default=str))


if __name__ == "__main__":
    main()
