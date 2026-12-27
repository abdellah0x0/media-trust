import uuid
import hashlib
import base64
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import settings
from app.db.session import get_db
from app.models import Content, Embedding, Fingerprint, RegistryEntry, User
from app.services.image_ingest import inspect_image
from app.services.manifests import append_registry_entry, make_manifest
from app.services.vision import find_similar
from app.services.watermark import insert_watermark

router = APIRouter(prefix="/contents", tags=["contenus"])


def content_payload(content: Content, fingerprint: Fingerprint | None = None) -> dict:
    return {
        "id": str(content.id), "title": content.title, "declared_author": content.declared_author,
        "description": content.description, "license": content.license,
        "declared_creation_date": content.declared_creation_date, "created_at": content.created_at,
        "sha256": content.sha256,
        "fingerprints": ({"phash": fingerprint.phash, "dhash": fingerprint.dhash} if fingerprint else None),
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_content(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(..., min_length=1, max_length=250),
    declared_author: str | None = Form(None, max_length=250),
    description: str | None = Form(None, max_length=10000),
    license: str | None = Form(None, max_length=120),
    declared_creation_date: str | None = Form(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    data = await file.read(settings.max_upload_bytes + 1)
    await file.close()
    try:
        facts = inspect_image(data, file.filename or "", settings.max_upload_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # A duplicate is detected globally, but we reveal no other account's identity or record.
    if db.scalar(select(Content.id).where(Content.sha256 == facts.sha256).limit(1)):
        raise HTTPException(status_code=409, detail="Cette image est déjà enregistrée dans MediaTrust")

    try:
        vector = await run_in_threadpool(request.app.state.embedding_service.extract, data)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Le service de représentation visuelle est indisponible") from exc

    parsed_date = None
    if declared_creation_date:
        from datetime import datetime
        try:
            parsed_date = datetime.fromisoformat(declared_creation_date.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Date déclarée invalide; utilisez le format ISO 8601") from exc

    short_watermark_id = uuid.uuid4().hex[:16]
    while db.scalar(select(Content.id).where(Content.watermark_id == short_watermark_id)):
        short_watermark_id = uuid.uuid4().hex[:16]
    try:
        protected_data = await run_in_threadpool(
            insert_watermark, data, short_watermark_id, request.app.state.security_keys.watermark_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Le tatouage DCT n'a pas pu être généré") from exc

    content_id = uuid.uuid4()
    owner_dir = Path(settings.storage_root).resolve() / str(user.id)
    destination = owner_dir / f"{content_id}{facts.suffix}"
    protected_destination = owner_dir / f"{content_id}-protected{facts.suffix}"
    content = Content(
        id=content_id, owner_id=user.id, title=title.strip(), declared_author=declared_author,
        description=description, license=license, declared_creation_date=parsed_date,
        original_path=str(destination), protected_path=str(protected_destination),
        sha256=facts.sha256, protected_sha256=hashlib.sha256(protected_data).hexdigest(),
        watermark_id=short_watermark_id,
    )
    try:
        owner_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with destination.open("xb") as stream:
            stream.write(data)
        with protected_destination.open("xb") as stream:
            stream.write(protected_data)
        db.add(content)
        db.flush()
        fingerprint = Fingerprint(content_id=content_id, phash=facts.phash, dhash=facts.dhash)
        db.add(fingerprint)
        db.add(Embedding(content_id=content_id, vector=vector))
        db.flush()
        manifest = make_manifest(content, fingerprint, request.app.state.security_keys)
        db.add(manifest)
        db.flush()
        registry_entry = append_registry_entry(db, content, manifest)
        db.commit()
        db.refresh(content)
    except IntegrityError as exc:
        db.rollback()
        destination.unlink(missing_ok=True)
        protected_destination.unlink(missing_ok=True)
        if "sha256" in str(exc.orig).lower():
            raise HTTPException(status_code=409, detail="Cette image est déjà enregistrée dans MediaTrust") from exc
        raise
    except Exception:
        db.rollback()
        destination.unlink(missing_ok=True)
        protected_destination.unlink(missing_ok=True)
        raise
    return content_payload(content, fingerprint) | {
        "width": facts.width, "height": facts.height,
        "protected_sha256": content.protected_sha256, "watermark_id": content.watermark_id,
        "registry_entry_hash": registry_entry.entry_hash,
    }


@router.post("/search-similar")
async def search_similar(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Find up to five candidates within the caller's own library."""
    data = await file.read(settings.max_upload_bytes + 1)
    await file.close()
    try:
        facts = inspect_image(data, file.filename or "", settings.max_upload_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        vector = await run_in_threadpool(request.app.state.embedding_service.extract, data)
        matches = await run_in_threadpool(
            find_similar, db, vector, facts.phash, facts.dhash,
            owner_id=user.id, top_k=5, candidate_pool=settings.embedding_candidate_pool,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="La recherche de similarité est indisponible") from exc
    return {
        "query_sha256": facts.sha256,
        "configured_threshold": (settings.fused_score_threshold if settings.perceptual_rule == "fused"
                                 else settings.embedding_similarity_threshold),
        "perceptual_rule": settings.perceptual_rule,
        "thresholds_calibrated": settings.thresholds_calibrated,
        "matches": matches,
    }


@router.get("")
def list_contents(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Content, Fingerprint).outerjoin(Fingerprint, Fingerprint.content_id == Content.id)
        .where(Content.owner_id == user.id).order_by(Content.created_at.desc())
    ).all()
    return [content_payload(content, fingerprint) for content, fingerprint in rows]


@router.get("/{content_id}")
def get_content(content_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    content = db.get(Content, content_id)
    if not content or content.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Contenu introuvable")
    fingerprint = db.scalar(select(Fingerprint).where(Fingerprint.content_id == content.id))
    return content_payload(content, fingerprint)


@router.get("/{content_id}/protected")
def get_protected_content(content_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    content = db.get(Content, content_id)
    if not content or content.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Contenu introuvable")
    if not content.protected_path:
        raise HTTPException(status_code=404, detail="Aucune version protégée n'est disponible")
    path = Path(content.protected_path).resolve()
    root = Path(settings.storage_root).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    return FileResponse(path, filename=f"{content.id}-protected{path.suffix}")


@router.get("/{content_id}/certificate")
def get_certificate(content_id: uuid.UUID, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.models import Manifest
    from app.services.manifests import check_registry_integrity, verify_content_files, verify_signature
    from app.services.watermark import extract_watermark

    content = db.get(Content, content_id)
    if not content or content.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Contenu introuvable")
    manifest = db.scalar(select(Manifest).where(Manifest.content_id == content.id))
    entry = db.scalar(select(RegistryEntry).where(RegistryEntry.content_id == content.id))
    if not manifest or not entry:
        raise HTTPException(status_code=404, detail="Certificat indisponible")
    extracted = {"watermark_id": None, "confidence": 0.0, "recognized": False}
    protected_path = Path(content.protected_path).resolve() if content.protected_path else None
    storage_root = Path(settings.storage_root).resolve()
    if protected_path and storage_root in protected_path.parents and protected_path.is_file():
        try:
            extracted = extract_watermark(
                protected_path.read_bytes(), request.app.state.security_keys.watermark_key,
            )
        except Exception:
            pass
    registry = check_registry_integrity(db)
    return {
        "content_id": str(content.id), "manifest": manifest.canonical_json,
        "signature": base64.b64encode(manifest.signature).decode("ascii"),
        "public_key": base64.b64encode(manifest.public_key).decode("ascii"),
        "signature_valid": verify_signature(manifest),
        "registry_entry": {"id": entry.id, "entry_hash": entry.entry_hash, "previous_hash": entry.previous_hash},
        "registry_integrity": registry["valid"],
        "registry_problems": registry["problems"],
        "files": verify_content_files(content, settings.storage_root),
        "watermark": {**extracted, "matches_manifest": extracted["watermark_id"] == content.watermark_id},
        "registry_problems": [problem for problem in registry["problems"] if problem["entry_id"] == entry.id],
    }


@router.get("/{content_id}/original")
def get_original_content(content_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    content = db.get(Content, content_id)
    if not content or content.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Contenu introuvable")
    path = Path(content.original_path).resolve()
    root = Path(settings.storage_root).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    return FileResponse(path, filename=f"{content.id}{path.suffix}")
