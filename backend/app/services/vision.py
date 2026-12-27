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


_PGVECTOR_VERSION: dict[str, tuple[int, ...]] = {}


def pgvector_version(db) -> tuple[int, ...]:
    """Installed pgvector version, cached per database URL."""
    from sqlalchemy import text

    key = str(db.get_bind().url)
    if key not in _PGVECTOR_VERSION:
        raw = db.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar() or "0"
        _PGVECTOR_VERSION[key] = tuple(int(part) for part in raw.split(".") if part.isdigit())
    return _PGVECTOR_VERSION[key]


def _hamming_sql(column, value_hex: str):
    """bit_count(column XOR value) on 64-bit hashes stored as 16 hex characters.

    The 'x' prefix makes PostgreSQL parse the text as a hexadecimal bit string;
    both operands are explicitly cast so no driver-dependent typing is involved.
    """
    from sqlalchemy import cast, func, literal
    from sqlalchemy.dialects.postgresql import BIT

    stored = cast(literal("x").op("||")(column), BIT(64))
    query = cast(literal("x" + value_hex), BIT(64))
    return func.bit_count(stored.op("#")(query))


def _postgres_candidates(db, query_vector, phash, dhash, owner_id, candidate_pool) -> set:
    """Vector neighbours (HNSW when available) plus near-hash rows, all in SQL."""
    from pgvector.sqlalchemy import HALFVEC
    from sqlalchemy import bindparam, cast, select, text

    from app.core.config import settings
    from app.models import Content, Embedding, Fingerprint

    if len(phash) != 16 or len(dhash) != 16:
        raise ValueError("Les empreintes perceptuelles doivent contenir 16 caractères hexadécimaux (64 bits)")
    version = pgvector_version(db)
    if version >= (0, 7):
        # HNSW cannot index vector(2048) (limit 2000); migration 0004 indexes the
        # half-precision expression instead, so the ORDER BY must use it too.
        db.execute(text(f"SET LOCAL hnsw.ef_search = {int(max(candidate_pool, settings.hnsw_ef_search, 40))}"))
        if version >= (0, 8) and owner_id is not None:
            # Keep scanning when the owner filter removes neighbours.
            db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        query = cast(bindparam("query_vector", query_vector, type_=HALFVEC(2048)), HALFVEC(2048))
        distance = cast(Embedding.vector, HALFVEC(2048)).cosine_distance(query)
    else:
        distance = Embedding.vector.cosine_distance(query_vector)
    owner_filter = Content.owner_id == owner_id if owner_id is not None else True
    vector_query = (select(Content.id).join(Embedding, Embedding.content_id == Content.id)
                    .where(owner_filter).order_by(distance).limit(candidate_pool))
    candidates = set(db.scalars(vector_query).all())

    p_distance = _hamming_sql(Fingerprint.phash, phash)
    d_distance = _hamming_sql(Fingerprint.dhash, dhash)
    hash_query = (select(Content.id).join(Fingerprint, Fingerprint.content_id == Content.id)
                  .where(owner_filter)
                  .where((p_distance <= settings.phash_hamming_threshold)
                         | (d_distance <= settings.dhash_hamming_threshold))
                  .order_by(p_distance + d_distance).limit(candidate_pool))
    candidates.update(db.scalars(hash_query).all())
    return candidates


def _generic_candidates(db, query_vector, phash, dhash, owner_id, candidate_pool) -> set:
    """Portable path (SQLite tests): same candidate rules computed in Python."""
    from sqlalchemy import select

    from app.core.config import settings
    from app.models import Content, Embedding, Fingerprint

    owner_filter = Content.owner_id == owner_id if owner_id is not None else True
    rows = db.execute(select(Content.id, Embedding.vector).join(Embedding, Embedding.content_id == Content.id)
                      .where(owner_filter)).all()
    by_cosine = sorted(rows, key=lambda row: -sum(a * b for a, b in zip(query_vector, row[1])))
    candidates = {content_id for content_id, _ in by_cosine[:candidate_pool]}
    hash_matches = []
    for content_id, stored_phash, stored_dhash in db.execute(
            select(Content.id, Fingerprint.phash, Fingerprint.dhash)
            .join(Fingerprint, Fingerprint.content_id == Content.id).where(owner_filter)).all():
        p_distance = hamming_hex(phash, stored_phash)
        d_distance = hamming_hex(dhash, stored_dhash)
        if p_distance <= settings.phash_hamming_threshold or d_distance <= settings.dhash_hamming_threshold:
            hash_matches.append((p_distance + d_distance, content_id))
    hash_matches.sort(key=lambda item: item[0])
    candidates.update(content_id for _, content_id in hash_matches[:candidate_pool])
    return candidates


def fused_score(cosine: float, p_hamming: int, d_hamming: int) -> float:
    from app.core.config import settings

    return (settings.fusion_weight_cosine * cosine
            + settings.fusion_weight_phash * (1 - p_hamming / 64)
            + settings.fusion_weight_dhash * (1 - d_hamming / 64))


def find_similar(db, query_vector: list[float], phash: str, dhash: str, *, owner_id=None,
                 top_k: int = 5, candidate_pool: int = 100) -> list[dict]:
    """Rank candidates using cosine plus both 64-bit perceptual Hamming distances.

    Candidates are the ``candidate_pool`` nearest embeddings (pgvector, HNSW
    index when pgvector >= 0.7) plus rows whose pHash or dHash is within the
    configured Hamming thresholds (computed in SQL). Only those candidates are
    reranked, so the work is bounded independently of the registry size.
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
    hamming_hex(phash, phash)  # validates the hexadecimal format before any SQL
    hamming_hex(dhash, dhash)

    if db.get_bind().dialect.name == "postgresql":
        candidate_ids = _postgres_candidates(db, query_vector, phash, dhash, owner_id, candidate_pool)
    else:
        candidate_ids = _generic_candidates(db, query_vector, phash, dhash, owner_id, candidate_pool)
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
        score = fused_score(cosine, p_hamming, d_hamming)
        results.append({
            "content_id": str(content.id), "title": content.title,
            "declared_author": content.declared_author, "created_at": content.created_at,
            "cosine_similarity": round(cosine, 6), "phash_hamming_distance": p_hamming,
            "dhash_hamming_distance": d_hamming, "similarity_score": round(score, 6),
            "above_configured_threshold": (score >= settings.fused_score_threshold
                                           if settings.perceptual_rule == "fused"
                                           else score >= settings.embedding_similarity_threshold),
        })
    return sorted(results, key=lambda item: item["similarity_score"], reverse=True)[:top_k]
