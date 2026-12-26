from __future__ import annotations

import io
import math

from PIL import Image


class ResNet50Embedding:
    """One immutable pretrained ResNet50 feature extractor per API process."""

    def __init__(self, device: str = "auto"):
        import torch
        from torch import nn
        from torchvision.models import ResNet50_Weights, resnet50

        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("TORCH_DEVICE=cuda, mais aucun GPU CUDA n'est disponible")
        if device not in {"cpu", "cuda"}:
            raise RuntimeError("TORCH_DEVICE doit valoir auto, cpu ou cuda")

        self.torch = torch
        self.device = torch.device(device)
        self.weights = ResNet50_Weights.IMAGENET1K_V2
        network = resnet50(weights=self.weights)
        network.fc = nn.Identity()
        self.model = network.to(self.device).eval()
        self.preprocess = self.weights.transforms()

    def extract(self, image_bytes: bytes) -> list[float]:
        with Image.open(io.BytesIO(image_bytes)) as image:
            rgb = image.convert("RGB")
            tensor = self.preprocess(rgb).unsqueeze(0).to(self.device)
        with self.torch.inference_mode():
            vector = self.model(tensor).flatten(start_dim=1)
            vector = self.torch.nn.functional.normalize(vector, p=2, dim=1)
        values = vector[0].detach().cpu().tolist()
        if len(values) != 2048 or not all(math.isfinite(value) for value in values):
            raise RuntimeError("ResNet50 a produit un embedding invalide")
        return values


def create_embedding_service(device: str = "auto") -> ResNet50Embedding:
    return ResNet50Embedding(device=device)


def hamming_hex(left: str, right: str) -> int:
    try:
        a, b = int(left, 16), int(right, 16)
    except ValueError as exc:
        raise ValueError("Empreinte perceptuelle mal formée") from exc
    if len(left) != len(right):
        raise ValueError("Les empreintes perceptuelles doivent avoir la même longueur")
    return (a ^ b).bit_count()


def find_similar(db, query_vector: list[float], phash: str, dhash: str, *, owner_id=None,
                 top_k: int = 5, candidate_pool: int = 100) -> list[dict]:
    """Rank candidates using cosine plus both 64-bit perceptual Hamming distances.

    Vector retrieval uses pgvector's cosine operator. The indexed content set is
    limited to the vector candidate pool plus near perceptual-hash candidates;
    detailed reranking is therefore bounded independently of registry size.
    """
    from sqlalchemy import select

    from app.core.config import settings
    from app.models import Content, Embedding, Fingerprint

    if len(query_vector) != 2048:
        raise ValueError("Un embedding ResNet50 de 2048 valeurs est requis")
    if top_k < 1 or top_k > 20:
        raise ValueError("top_k doit être compris entre 1 et 20")
    if candidate_pool < top_k:
        candidate_pool = top_k

    vector_distance = Embedding.vector.cosine_distance(query_vector)
    vector_query = (select(Content.id)
                    .join(Embedding, Embedding.content_id == Content.id)
                    .where(Content.owner_id == owner_id if owner_id is not None else True)
                    .order_by(vector_distance)
                    .limit(candidate_pool))
    candidate_ids = set(db.scalars(vector_query).all())

    # Hashes are stored as hexadecimal strings. Computing XOR/popcount in Python
    # avoids relying on PostgreSQL's text-to-bit casting rules, which vary across
    # drivers and were causing transformed-image verification requests to fail.
    hash_query = (select(Content.id, Fingerprint.phash, Fingerprint.dhash)
                  .join(Fingerprint, Fingerprint.content_id == Content.id)
                  .where(Content.owner_id == owner_id if owner_id is not None else True))
    hash_matches = []
    for content_id, stored_phash, stored_dhash in db.execute(hash_query).all():
        p_distance = hamming_hex(phash, stored_phash)
        d_distance = hamming_hex(dhash, stored_dhash)
        if p_distance <= settings.phash_hamming_threshold or d_distance <= settings.dhash_hamming_threshold:
            hash_matches.append((p_distance + d_distance, content_id))
    hash_matches.sort(key=lambda item: item[0])
    candidate_ids.update(content_id for _, content_id in hash_matches[:candidate_pool])
    if not candidate_ids:
        return []

    rows = db.execute(
        select(Content, Fingerprint, Embedding)
        .join(Fingerprint, Fingerprint.content_id == Content.id)
        .join(Embedding, Embedding.content_id == Content.id)
        .where(Content.id.in_(candidate_ids))
    ).all()
    results = []
    for content, fingerprints, embedding in rows:
        cosine = max(-1.0, min(1.0, sum(a * b for a, b in zip(query_vector, embedding.vector))))
        p_hamming = hamming_hex(phash, fingerprints.phash)
        d_hamming = hamming_hex(dhash, fingerprints.dhash)
        p_similarity = 1 - p_hamming / 64
        d_similarity = 1 - d_hamming / 64
        score = .70 * cosine + .15 * p_similarity + .15 * d_similarity
        results.append({
            "content_id": str(content.id), "title": content.title,
            "declared_author": content.declared_author, "created_at": content.created_at,
            "cosine_similarity": round(cosine, 6), "phash_hamming_distance": p_hamming,
            "dhash_hamming_distance": d_hamming, "similarity_score": round(score, 6),
            "above_configured_threshold": score >= settings.embedding_similarity_threshold,
        })
    return sorted(results, key=lambda item: item["similarity_score"], reverse=True)[:top_k]
