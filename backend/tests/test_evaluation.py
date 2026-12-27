import io

import numpy as np
import pytest
from PIL import Image

from app.core.config import settings
from app.services.verification import perceptual_match
from app.services.vision import fused_score, hamming_hex
from evaluation import corpus
from evaluation.metrics import wilson
from evaluation.scoring import FPR_MODE, Signals, allowed_false_matches, any_rule, hamming_matrix, rank, threshold_at_fpr
from evaluation.transforms import FAMILIES, TRANSFORMS, apply_transform


def sample_image(seed=3, size=(160, 120)):
    rng = np.random.default_rng(seed)
    array = rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
    array[30:90, 40:120] = (220, 40, 60)
    return Image.fromarray(array)


def test_transforms_cover_the_families_required_by_the_specification():
    assert {"jpeg", "resize", "crop", "rotation", "filter", "screenshot", "format"} <= set(FAMILIES)


@pytest.mark.parametrize("transform", [t.name for t in TRANSFORMS])
def test_each_transform_is_deterministic_and_decodable(transform):
    image = sample_image()
    first, suffix = apply_transform(image, transform, seed=11)
    second, _ = apply_transform(image, transform, seed=11)
    assert first == second
    assert suffix in {".jpg", ".png"}
    with Image.open(io.BytesIO(first)) as decoded:
        assert decoded.format == ("JPEG" if suffix == ".jpg" else "PNG")
        assert min(decoded.size) >= 16


def test_split_is_decided_by_source_hash_and_stays_stable():
    sha = "ab" * 32
    assert corpus.split_for(sha, (0.2, 0.4, 0.4)) == corpus.split_for(sha, (0.2, 0.4, 0.4))
    assert corpus.role_for(sha, 0.0) == "reference"
    assert corpus.role_for(sha, 1.0) == "distractor"


def test_build_sources_skips_duplicates_and_small_images(tmp_path):
    big = sample_image(size=(200, 200))
    big.save(tmp_path / "a.png")
    big.save(tmp_path / "copy.png")
    sample_image(size=(40, 40)).save(tmp_path / "tiny.png")
    sources = corpus.build_sources(tmp_path, "local", min_side=128)
    assert len(sources) == 1
    assert sources[0].split in {"train", "val", "test"}


def test_hamming_matrix_matches_production_hamming():
    rng = np.random.default_rng(5)
    left = rng.integers(0, 2**63, 6, dtype=np.int64).astype(np.uint64)
    right = rng.integers(0, 2**63, 4, dtype=np.int64).astype(np.uint64)
    matrix = hamming_matrix(left, right)
    for i, a in enumerate(left):
        for j, b in enumerate(right):
            assert matrix[i, j] == hamming_hex(f"{int(a):016x}", f"{int(b):016x}")


def test_threshold_respects_the_false_match_budget(monkeypatch):
    negatives = np.linspace(0, 1, 1000)
    monkeypatch.setitem(FPR_MODE, "value", "point")
    threshold = threshold_at_fpr(negatives, 0.01)
    assert (negatives >= threshold).sum() == 10
    monkeypatch.setitem(FPR_MODE, "value", "upper")
    strict = threshold_at_fpr(negatives, 0.01)
    allowed = (negatives >= strict).sum()
    assert allowed == allowed_false_matches(1000, 0.01) < 10
    assert wilson(int(allowed), 1000)["high"] <= 0.01
    assert threshold_at_fpr(np.array([-np.inf, -np.inf]), 0.01) == float("-inf")


def test_rank_uses_the_fused_score_and_candidate_rules():
    cosine = np.array([[0.95, 0.60, 0.10]], dtype=np.float32)
    phash = np.array([[30, 2, 40]], dtype=np.int16)
    dhash = np.array([[30, 3, 40]], dtype=np.int16)
    order = np.argsort(-cosine, axis=1)
    cos_rank = np.empty_like(order)
    cos_rank[0, order[0]] = np.arange(3)
    signals = Signals(cosine, phash, dhash, cos_rank)
    # Pool of one: only the best cosine plus the hash-near reference are candidates.
    ranked = rank(signals, (0.5, 0.25, 0.25), pool=1, phash_t=16, dhash_t=16, true_index=np.array([2]))
    expected = [0.5 * 0.95 + 0.25 * (1 - 30 / 64) * 2, 0.5 * 0.60 + 0.25 * (1 - 2 / 64) + 0.25 * (1 - 3 / 64)]
    assert ranked.top[0] == int(np.argmax(expected))
    assert ranked.true_rank[0] == 10**9  # reference 2 is outside the candidate set
    assert any_rule(np.array([0.5]), np.array([10]), np.array([40]), 0.9, 16, 16)[0]


def test_wilson_interval_contains_the_proportion():
    result = wilson(90, 100)
    assert result["low"] < 0.9 < result["high"]
    assert wilson(0, 0)["value"] is None


def test_fused_score_and_perceptual_rule_follow_configuration(monkeypatch):
    monkeypatch.setattr(settings, "fusion_weight_cosine", 1.0)
    monkeypatch.setattr(settings, "fusion_weight_phash", 0.0)
    monkeypatch.setattr(settings, "fusion_weight_dhash", 0.0)
    assert fused_score(0.8, 64, 64) == pytest.approx(0.8)
    candidate = {"cosine_similarity": 0.8, "phash_hamming_distance": 10, "dhash_hamming_distance": 40}

    monkeypatch.setattr(settings, "perceptual_rule", "any")
    monkeypatch.setattr(settings, "phash_hamming_threshold", 16)
    assert perceptual_match(candidate)  # pHash alone is enough

    monkeypatch.setattr(settings, "perceptual_rule", "fused")
    monkeypatch.setattr(settings, "fused_score_threshold", 0.85)
    assert not perceptual_match(candidate)
    monkeypatch.setattr(settings, "fused_score_threshold", 0.75)
    assert perceptual_match(candidate)
