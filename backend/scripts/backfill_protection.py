"""Watermark and certify originals registered before phase 4."""
import hashlib
import uuid
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Content, Fingerprint, Manifest
from app.services.keys import load_or_create_keys
from app.services.manifests import append_registry_entry, make_manifest
from app.services.watermark import insert_watermark


def main():
    keys = load_or_create_keys(settings.key_storage_root)
    with SessionLocal() as db:
        contents = db.scalars(select(Content).where(Content.watermark_id.is_(None))).all()
        print(f"Contenus sans preuve signe/tatouage: {len(contents)}")
        for content in contents:
            original = Path(content.original_path)
            if not original.is_file():
                print(f"Ignore {content.id}: original absent")
                continue
            watermark_id = uuid.uuid4().hex[:16]
            while db.scalar(select(Content.id).where(Content.watermark_id == watermark_id)):
                watermark_id = uuid.uuid4().hex[:16]
            try:
                protected = insert_watermark(original.read_bytes(), watermark_id, keys.watermark_key)
            except ValueError as exc:
                print(f"Ignore {content.id}: {exc}")
                continue
            protected_path = original.with_name(f"{content.id}-protected{original.suffix}")
            try:
                protected_path.write_bytes(protected)
                content.protected_path = str(protected_path.resolve())
                content.protected_sha256 = hashlib.sha256(protected).hexdigest()
                content.watermark_id = watermark_id
                fingerprint = db.scalar(select(Fingerprint).where(Fingerprint.content_id == content.id))
                if fingerprint is None:
                    raise RuntimeError("empreinte perceptuelle absente")
                manifest = make_manifest(content, fingerprint, keys)
                db.add(manifest)
                db.flush()
                append_registry_entry(db, content, manifest)
                db.commit()
            except Exception:
                db.rollback()
                protected_path.unlink(missing_ok=True)
                raise
            print(f"Preuve creee: {content.id}")


if __name__ == "__main__":
    main()
