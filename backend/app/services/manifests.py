from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select, text

from app.models import Content, Fingerprint, Manifest, RegistryEntry
from app.services.keys import SecurityKeys, is_trusted


def canonical_json_bytes(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _date_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def public_key_bytes(keys: SecurityKeys) -> bytes:
    return keys.signing_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def make_manifest(content: Content, fingerprint: Fingerprint, keys: SecurityKeys) -> Manifest:
    registered_at = content.created_at or datetime.now(timezone.utc)
    data = {
        "schema_version": 1,
        "content_id": str(content.id),
        "watermark_id": content.watermark_id,
        "title": content.title,
        "declared_author": content.declared_author,
        "description": content.description,
        "license": content.license,
        "declared_creation_date": _date_iso(content.declared_creation_date),
        "registered_at": _date_iso(registered_at),
        "original_sha256": content.sha256,
        "protected_sha256": content.protected_sha256,
        "phash": fingerprint.phash,
        "dhash": fingerprint.dhash,
    }
    signature = keys.signing_key.sign(canonical_json_bytes(data))
    return Manifest(content_id=content.id, canonical_json=data, signature=signature, public_key=public_key_bytes(keys))


def verify_signature(manifest: Manifest) -> bool:
    if not is_trusted(manifest.public_key):
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(manifest.public_key)
        key.verify(manifest.signature, canonical_json_bytes(manifest.canonical_json))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def registry_entry_hash(content_id: uuid.UUID, original_sha256: str, protected_sha256: str,
                        signature: bytes, previous_hash: str | None) -> str:
    entry = {
        "content_id": str(content_id),
        "original_sha256": original_sha256,
        "protected_sha256": protected_sha256,
        "manifest_signature": base64.b64encode(signature).decode("ascii"),
        "previous_hash": previous_hash,
    }
    return hashlib.sha256(canonical_json_bytes(entry)).hexdigest()


def append_registry_entry(db, content: Content, manifest: Manifest) -> RegistryEntry:
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 0x4D5452555354})
    latest = db.scalar(select(RegistryEntry).order_by(RegistryEntry.id.desc()).limit(1).with_for_update())
    previous = latest.entry_hash if latest else None
    entry = RegistryEntry(
        content_id=content.id,
        previous_hash=previous,
        entry_hash=registry_entry_hash(content.id, content.sha256, content.protected_sha256 or "", manifest.signature, previous),
    )
    db.add(entry)
    return entry


def check_registry_integrity(db) -> dict:
    rows = db.execute(
        select(RegistryEntry, Content, Manifest, Fingerprint)
        .join(Content, Content.id == RegistryEntry.content_id)
        .outerjoin(Manifest, Manifest.content_id == Content.id)
        .outerjoin(Fingerprint, Fingerprint.content_id == Content.id)
        .order_by(RegistryEntry.id.asc())
    ).all()
    problems: list[dict] = []
    previous = None
    for entry, content, manifest, fingerprint in rows:
        if entry.previous_hash != previous:
            problems.append({"entry_id": entry.id, "issue": "previous_hash_mismatch"})
        if manifest is None:
            problems.append({"entry_id": entry.id, "issue": "manifest_missing"})
            previous = entry.entry_hash
            continue
        if not verify_signature(manifest):
            problems.append({"entry_id": entry.id, "issue": "signature_invalid"})
        signed = manifest.canonical_json if isinstance(manifest.canonical_json, dict) else {}
        if not signed:
            problems.append({"entry_id": entry.id, "issue": "manifest_malformed"})
        if (signed.get("content_id") != str(content.id)
                or signed.get("original_sha256") != content.sha256
                or signed.get("protected_sha256") != content.protected_sha256
                or signed.get("watermark_id") != content.watermark_id
                or signed.get("title") != content.title
                or signed.get("declared_author") != content.declared_author
                or signed.get("description") != content.description
                or signed.get("license") != content.license
                or signed.get("declared_creation_date") != _date_iso(content.declared_creation_date)
                or signed.get("registered_at") != _date_iso(content.created_at)
                or fingerprint is None
                or signed.get("phash") != fingerprint.phash
                or signed.get("dhash") != fingerprint.dhash):
            problems.append({"entry_id": entry.id, "issue": "manifest_content_mismatch"})
        expected = registry_entry_hash(content.id, content.sha256, content.protected_sha256 or "", manifest.signature, entry.previous_hash)
        if expected != entry.entry_hash:
            problems.append({"entry_id": entry.id, "issue": "entry_hash_mismatch"})
        previous = entry.entry_hash
    return {"valid": not problems, "entries_checked": len(rows), "head_hash": previous, "problems": problems}


def verify_content_files(content: Content, storage_root: str) -> dict:
    root = Path(storage_root).resolve()

    def matches(path_value: str | None, expected: str | None) -> bool:
        if not path_value or not expected:
            return False
        path = Path(path_value).resolve()
        if root not in path.parents:
            return False
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return False
        return digest == expected

    return {
        "original_sha256_valid": matches(content.original_path, content.sha256),
        "protected_sha256_valid": matches(content.protected_path, content.protected_sha256),
    }
