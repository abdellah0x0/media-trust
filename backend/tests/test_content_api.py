import io
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.config import settings
from app.core.security import create_access_token
import app.main as main_module
from app.main import app
from app.models import Content, Embedding, Fingerprint, User
from app.models import Manifest, RegistryEntry


def image_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (128, 128), (40, 90, 130)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_register_and_detect_exact_duplicate(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "phase-two-test-secret-at-least-32-characters")
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "key_storage_root", str(tmp_path / "keys"))
    class FakeEmbeddingService:
        def extract(self, data):
            return [1 / (2048 ** .5)] * 2048
    monkeypatch.setattr(main_module, "create_embedding_service", lambda _device: FakeEmbeddingService())
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    User.__table__.create(engine)
    Content.__table__.create(engine)
    Fingerprint.__table__.create(engine)
    Embedding.__table__.create(engine)
    Manifest.__table__.create(engine)
    RegistryEntry.__table__.create(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    user_id = uuid.uuid4()
    with TestingSession() as db:
        db.add(User(id=user_id, email="owner@example.test", password_hash="unused"))
        db.commit()

    def override_db():
        with TestingSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
            payload = {"title": "Image originale", "declared_author": "Auteur"}
            first = client.post("/api/contents/register", headers=headers, data=payload,
                                files={"file": ("original.png", image_bytes(), "image/png")})
            assert first.status_code == 201, first.text
            assert first.json()["sha256"]
            assert first.json()["fingerprints"]["phash"]
            assert len(client.get("/api/contents", headers=headers).json()) == 1
            assert first.json()["protected_sha256"]
            certificate = client.get(f"/api/contents/{first.json()['id']}/certificate", headers=headers)
            assert certificate.status_code == 200
            assert certificate.json()["signature_valid"] is True
            assert certificate.json()["registry_integrity"] is True
            assert certificate.json()["watermark"]["matches_manifest"] is True

            duplicate = client.post("/api/contents/register", headers=headers, data=payload,
                                    files={"file": ("copy.png", image_bytes(), "image/png")})
            assert duplicate.status_code == 409
            assert len(client.get("/api/contents", headers=headers).json()) == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
