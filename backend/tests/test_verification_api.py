import hashlib
import io
import uuid

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main_module
from app.api.deps import get_db
from app.core.config import settings
from app.core.security import create_access_token
from app.main import app
from app.models import Content, Embedding, Fingerprint, Manifest, RegistryEntry, User, Verification
from app.services.keys import load_or_create_keys
from app.services.manifests import append_registry_entry, make_manifest


def png_bytes(image=None):
    if image is None:
        rng = np.random.default_rng(73)
        image = rng.integers(0, 255, (256, 256, 3), dtype=np.uint8)
        cv2.circle(image, (120, 120), 55, (255, 30, 90), 7)
    output = io.BytesIO()
    Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)).save(output, format="PNG")
    return output.getvalue()


class FakeEmbedding:
    def extract(self, _data):
        return [1 / (2048 ** .5)] * 2048


@pytest.fixture
def verifier(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "phase-five-test-secret-at-least-32-characters")
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "key_storage_root", str(tmp_path / "keys"))
    monkeypatch.setattr(main_module, "create_embedding_service", lambda _device: FakeEmbedding())
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    tables = (User.__table__, Content.__table__, Fingerprint.__table__, Embedding.__table__, Manifest.__table__, RegistryEntry.__table__, Verification.__table__)
    for table in tables:
        table.create(engine)
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    user_id = uuid.uuid4()
    with sessions() as db:
        db.add(User(id=user_id, email="verify@example.test", password_hash="unused")); db.commit()

    def override_db():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            yield client, sessions, user_id, {"Authorization": f"Bearer {create_access_token(str(user_id))}"}, tmp_path
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def add_registered_source(sessions, user_id, root, data):
    from app.core.config import settings as app_settings
    keys = load_or_create_keys(app_settings.key_storage_root)
    content_id = uuid.uuid4()
    owner_dir = root / str(user_id)
    owner_dir.mkdir(parents=True, exist_ok=True)
    original = owner_dir / f"{content_id}.png"
    protected = owner_dir / f"{content_id}-protected.png"
    original.write_bytes(data)
    protected.write_bytes(data)
    with sessions() as db:
        content = Content(id=content_id, owner_id=user_id, title="Registered test image", declared_author="Test author",
                          original_path=str(original), protected_path=str(protected),
                          sha256=hashlib.sha256(data).hexdigest(), protected_sha256=hashlib.sha256(data).hexdigest(),
                          watermark_id="1a2b3c4d5e6f7890")
        db.add(content); db.flush()
        fingerprint = Fingerprint(content_id=content_id, phash="0" * 16, dhash="f" * 16)
        db.add(fingerprint); db.flush()
        manifest = make_manifest(content, fingerprint, keys)
        db.add(manifest); db.flush(); append_registry_entry(db, content, manifest); db.commit()
    return content_id, data


def test_empty_registry_returns_unknown_and_does_not_store_submission(verifier, monkeypatch):
    client, sessions, user_id, headers, tmp_path = verifier
    monkeypatch.setattr("app.services.verification.find_similar", lambda *a, **k: [])
    response = client.post("/api/verify", headers=headers, files={"file": ("unknown.png", png_bytes(), "image/png")})
    assert response.status_code == 200, response.text
    assert response.json()["verdict"] == "UNKNOWN"
    assert response.json()["submitted_image_retained"] is False
    with sessions() as db:
        assert db.scalar(select(Verification).where(Verification.user_id == user_id)) is not None
    assert not list((tmp_path / "storage").rglob("*.png"))


def test_exact_file_is_authentic_only_with_valid_proofs(verifier):
    client, sessions, user_id, headers, tmp_path = verifier
    content_id, original = add_registered_source(sessions, user_id, tmp_path / "storage", png_bytes())
    response = client.post("/api/verify", headers=headers, files={"file": ("same.png", original, "image/png")})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["verdict"] == "AUTHENTIC"
    assert result["signature_valid"] and result["registry_integrity"]
    assert result["sha256"]["matched_version"] == "original"
    pdf = client.get(f"/api/verifications/{result['verification_id']}/report", headers=headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    with_submitted = client.post(f"/api/verifications/{result['verification_id']}/report/export", headers=headers,
                                 files={"file": ("same.png", original, "image/png")})
    assert with_submitted.status_code == 200 and with_submitted.content.startswith(b"%PDF")


def test_exact_file_with_invalid_signature_is_not_authenticated(verifier):
    client, sessions, user_id, headers, tmp_path = verifier
    _, original = add_registered_source(sessions, user_id, tmp_path / "storage", png_bytes())
    with sessions() as db:
        manifest = db.scalar(select(Manifest))
        manifest.signature = b"x" * 64
        db.commit()
    response = client.post("/api/verify", headers=headers, files={"file": ("same.png", original, "image/png")})
    assert response.status_code == 200
    assert response.json()["verdict"] == "UNKNOWN"
    assert response.json()["signature_valid"] is False
    assert response.json()["alerts"]


@pytest.mark.parametrize("variant", ["jpeg_compression", "resize", "crop", "brightness"])
def test_common_transformations_are_reported_as_probable_copies(verifier, monkeypatch, variant):
    client, sessions, user_id, headers, tmp_path = verifier
    image = np.random.default_rng(73).integers(0, 255, (256, 256, 3), dtype=np.uint8)
    cv2.circle(image, (120, 120), 55, (255, 30, 90), 7)
    source = png_bytes(image)
    content_id, _ = add_registered_source(sessions, user_id, tmp_path / "storage", source)
    monkeypatch.setattr("app.services.verification.find_similar", lambda *a, **k: [{
        "content_id": str(content_id), "title": "Registered test image", "declared_author": "Test author",
        "cosine_similarity": .96, "similarity_score": .96,
        "phash_hamming_distance": 2, "dhash_hamming_distance": 3,
    }])
    if variant == "jpeg_compression":
        data = io.BytesIO(); Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)).save(data, format="JPEG", quality=78); submitted = data.getvalue(); name = "transformed.jpg"
    elif variant == "resize":
        submitted = png_bytes(cv2.resize(image, (180, 180), interpolation=cv2.INTER_AREA)); name = "resized.png"
    elif variant == "crop":
        submitted = png_bytes(image[20:236, 20:236]); name = "crop.png"
    else:
        submitted = png_bytes(cv2.convertScaleAbs(image, alpha=.82, beta=16)); name = "brightness.png"
    response = client.post("/api/verify", headers=headers, files={"file": (name, submitted, "image/jpeg" if name.endswith("jpg") else "image/png")})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["verdict"] == "TRANSFORMED_COPY"
    assert result["comparison"]["ssim"] > settings.ssim_transformed_threshold
