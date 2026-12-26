import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Content, Fingerprint, Manifest, RegistryEntry, User
from app.services.keys import load_or_create_keys
from app.services.manifests import append_registry_entry, check_registry_integrity, make_manifest, verify_signature


def test_signed_manifest_and_registry_chain_detect_tampering(tmp_path):
    keys = load_or_create_keys(str(tmp_path / "keys"))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in (User.__table__, Content.__table__, Fingerprint.__table__, Manifest.__table__, RegistryEntry.__table__):
        table.create(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with TestingSession() as db:
        user = User(email="proof@example.test", password_hash="unused")
        db.add(user); db.flush()
        content = Content(owner_id=user.id, title="Image", original_path="/tmp/original.png",
                          protected_path="/tmp/protected.png", sha256="a" * 64,
                          protected_sha256="b" * 64, watermark_id="9f2a1bc4d5037e81")
        db.add(content); db.flush()
        fingerprint = Fingerprint(content_id=content.id, phash="0" * 16, dhash="f" * 16)
        db.add(fingerprint); db.flush()
        manifest = make_manifest(content, fingerprint, keys)
        db.add(manifest); db.flush()
        append_registry_entry(db, content, manifest)
        db.commit()
        assert verify_signature(manifest)
        assert check_registry_integrity(db)["valid"]

        content.title = "Changed after signing"
        db.commit()
        result = check_registry_integrity(db)
        assert not result["valid"]
        assert any(problem["issue"] == "manifest_content_mismatch" for problem in result["problems"])

        manifest.signature = b"x" * 64
        db.commit()
        assert not verify_signature(manifest)
        assert not check_registry_integrity(db)["valid"]
    engine.dispose()
