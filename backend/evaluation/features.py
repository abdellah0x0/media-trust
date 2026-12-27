from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from app.services.image_ingest import inspect_image

MAX_BYTES = 50 * 1024 * 1024  # evaluation files may exceed the API's 15 MB limit


def hex_to_u64(value: str) -> np.uint64:
    return np.uint64(int(value, 16))


def compute(paths: list[str], extractor, log_every: int = 100) -> dict[str, np.ndarray]:
    count = len(paths)
    sha = np.empty(count, dtype="<U64")
    phash = np.zeros(count, dtype=np.uint64)
    dhash = np.zeros(count, dtype=np.uint64)
    vectors = np.zeros((count, 2048), dtype=np.float32)
    hash_ms = np.zeros(count, dtype=np.float32)
    embed_ms = np.zeros(count, dtype=np.float32)
    ok = np.ones(count, dtype=bool)
    started = time.perf_counter()
    for index, path in enumerate(paths):
        data = Path(path).read_bytes()
        try:
            t0 = time.perf_counter()
            facts = inspect_image(data, Path(path).name, MAX_BYTES)
            t1 = time.perf_counter()
            vector = extractor.extract(data)
            t2 = time.perf_counter()
        except Exception as exc:  # unreadable variant: keep row, flag it
            print(f"Échec des empreintes pour {path}: {exc}")
            ok[index] = False
            continue
        sha[index] = facts.sha256
        phash[index] = hex_to_u64(facts.phash)
        dhash[index] = hex_to_u64(facts.dhash)
        vectors[index] = vector
        hash_ms[index] = (t1 - t0) * 1000
        embed_ms[index] = (t2 - t1) * 1000
        if (index + 1) % log_every == 0:
            rate = (index + 1) / (time.perf_counter() - started)
            print(f"Empreintes: {index + 1}/{count} ({rate:.1f} img/s)")
    return {"sha256": sha, "phash": phash, "dhash": dhash, "vectors": vectors,
            "hash_ms": hash_ms, "embed_ms": embed_ms, "ok": ok}


def save(path: Path, ids: list[str], features: dict[str, np.ndarray]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, ids=np.array(ids), **features)


def load(path: Path) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as data:
        return {key: data[key] for key in data.files}
