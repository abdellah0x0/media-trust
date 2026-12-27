from __future__ import annotations

import argparse
import csv
from pathlib import Path

from app.services.vision import create_embedding_service
from evaluation import corpus, features


def main():
    parser = argparse.ArgumentParser(description="Calcule les empreintes de production (SHA-256, pHash, dHash, ResNet50).")
    parser.add_argument("--data", type=Path, default=Path("data/evaluation"))
    parser.add_argument("--device", default="cpu", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--splits", default="val,test")
    args = parser.parse_args()
    splits = set(args.splits.split(","))

    sources = corpus.read_sources(args.data / "sources.csv")
    index = [s for s in sources if s.role == "filler" or (s.role == "reference" and s.split in splits)]
    with (args.data / "queries.csv").open(encoding="utf-8") as stream:
        queries = list(csv.DictReader(stream))

    print("Chargement de ResNet50 (poids ImageNet, identiques à l'API)...")
    extractor = create_embedding_service(args.device)

    print(f"Index: {len(index)} sources")
    features.save(args.data / "features_index.npz", [s.source_id for s in index],
                  features.compute([s.path for s in index], extractor))
    print(f"Requêtes: {len(queries)}")
    features.save(args.data / "features_queries.npz", [q["query_id"] for q in queries],
                  features.compute([q["path"] for q in queries], extractor))
    print("Empreintes enregistrées.")


if __name__ == "__main__":
    main()
