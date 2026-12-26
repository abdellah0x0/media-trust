from __future__ import annotations

import base64
import io
import uuid
from html import escape
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image as PdfImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import settings
from app.db.session import get_db
from app.models import Content, User, Verification
from app.services.image_ingest import inspect_image
from app.services.verification import analyze_image, store_heatmap

router = APIRouter(tags=["vérifications"])


def verification_payload(row: Verification) -> dict:
    result = dict(row.result)
    if isinstance(result.get("comparison"), dict):
        result["comparison"] = {k: v for k, v in result["comparison"].items() if k != "heatmap_path"}
    return {"id": str(row.id), "verdict": row.verdict, "created_at": row.created_at, "result": result}


@router.post("/verify")
def verify_image(request: Request, file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = file.file.read(settings.max_upload_bytes + 1)
    filename = file.filename or ""
    file.file.close()
    try:
        facts = inspect_image(data, filename, settings.max_upload_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        response, persisted, heatmap = analyze_image(
            db, data, facts, request.app.state.security_keys, request.app.state.embedding_service, user.id,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Le service de vérification a rencontré une erreur technique") from exc

    heatmap_path = persisted.get("comparison", {}).get("heatmap_path")
    stored_path = None
    try:
        if heatmap and heatmap_path:
            stored_path = store_heatmap(heatmap_path, heatmap)
        record = Verification(user_id=user.id, verdict=response["verdict"],
                              matched_content_id=uuid.UUID(response["matched_content"]["id"]) if response.get("matched_content") else None,
                              result=persisted)
        db.add(record)
        db.commit()
        db.refresh(record)
    except Exception:
        db.rollback()
        if stored_path:
            Path(stored_path).unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail="Impossible d'enregistrer le rapport de vérification")

    response["verification_id"] = str(record.id)
    response["report_url"] = f"/api/verifications/{record.id}/report"
    response["difference_map_base64"] = base64.b64encode(heatmap).decode("ascii") if heatmap else None
    return response


@router.get("/verifications")
def list_verifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Verification).where(Verification.user_id == user.id).order_by(Verification.created_at.desc()).limit(200)).all()
    return [verification_payload(row) for row in rows]


@router.get("/verifications/{verification_id}")
def get_verification(verification_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.get(Verification, verification_id)
    if not row or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Vérification introuvable")
    payload = verification_payload(row)
    relative = row.result.get("comparison", {}).get("heatmap_path")
    if relative:
        root = Path(settings.storage_root).resolve()
        path = (root / relative).resolve()
        if root in path.parents and path.is_file():
            try:
                payload["result"]["difference_map_base64"] = base64.b64encode(path.read_bytes()).decode("ascii")
            except OSError:
                pass
    return payload


def _build_pdf(verification_id: uuid.UUID, user: User, db: Session, submitted_bytes: bytes | None = None):
    row = db.get(Verification, verification_id)
    if not row or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Rapport introuvable")
    result = row.result
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ReportTitle", parent=styles["Title"], textColor=colors.HexColor("#0b2940"), alignment=TA_CENTER))
    styles.add(ParagraphStyle(name="Small", parent=styles["BodyText"], fontSize=8, leading=11))
    story = [Paragraph("MediaTrust — rapport de vérification", styles["ReportTitle"]), Spacer(1, 5 * mm)]
    verdict_colors = {"AUTHENTIC": "#16845b", "TRANSFORMED_COPY": "#c27a17", "UNKNOWN": "#637381"}
    verdict = escape(row.verdict)
    story.append(Paragraph(f"<font color='{verdict_colors.get(row.verdict, '#637381')}'><b>Verdict : {verdict}</b></font>", styles["Heading2"]))
    story.append(Paragraph(escape(result.get("explanation", "")), styles["BodyText"]))
    story.append(Spacer(1, 3 * mm))
    matched = result.get("matched_content") or {}
    rows = [
        ["Auteur déclaré", matched.get("declared_author") or "Non renseigné"],
        ["Date d’enregistrement", matched.get("created_at") or "—"],
        ["Score de similarité", str(result.get("similarity_score", 0))],
        ["SHA-256 soumis", result.get("sha256", {}).get("submitted", "—")],
        ["Tatouage reconnu", str(result.get("watermark", {}).get("recognized", False))],
        ["Signature valide", str(result.get("signature_valid"))],
        ["Intégrité du registre", str(result.get("registry_integrity"))],
        ["SSIM après alignement", str(result.get("comparison", {}).get("ssim"))],
    ]
    table = Table(rows, colWidths=[48 * mm, 125 * mm])
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef4f6")),
                               ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#243b4b")),
                               ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#dce5e9")),
                               ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [table, Spacer(1, 5 * mm)]

    candidate = None
    if matched.get("id"):
        candidate = db.get(Content, uuid.UUID(matched["id"]))
    if candidate and candidate.owner_id == user.id and candidate.original_path:
        original_path = Path(candidate.original_path).resolve()
        root = Path(settings.storage_root).resolve()
        if root in original_path.parents and original_path.is_file():
            story.append(Paragraph("Original enregistré (votre contenu)", styles["Heading3"]))
            story.append(PdfImage(str(original_path), width=75 * mm, height=55 * mm, kind="proportional"))
            story.append(Spacer(1, 4 * mm))
    else:
        story.append(Paragraph("Image source non incluse : elle n’appartient pas à votre compte ou n’est plus accessible.", styles["Small"]))
    if submitted_bytes:
        story.append(Paragraph("Image soumise (transmise uniquement pour cet export)", styles["Heading3"]))
        story.append(PdfImage(io.BytesIO(submitted_bytes), width=75 * mm, height=55 * mm, kind="proportional"))
        story.append(Spacer(1, 4 * mm))
    comparison = result.get("comparison", {})
    heatmap_relative = comparison.get("heatmap_path")
    if heatmap_relative:
        heatmap_path = (Path(settings.storage_root) / heatmap_relative).resolve()
        root = Path(settings.storage_root).resolve()
        if root in heatmap_path.parents and heatmap_path.is_file():
            story.append(Paragraph("Carte de chaleur des différences", styles["Heading3"]))
            story.append(PdfImage(str(heatmap_path), width=100 * mm, height=65 * mm, kind="proportional"))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph("L’image soumise n’est pas conservée par MediaTrust. UNKNOWN indique l’absence de correspondance fiable et ne signifie pas falsifiée. Une correspondance visuelle ne constitue pas à elle seule une preuve de copie.", styles["Small"]))
    if result.get("alerts"):
        story.append(Spacer(1, 3 * mm))
        story.append(Paragraph("Alertes", styles["Heading3"]))
        story.extend(Paragraph("• " + escape(alert), styles["Small"]) for alert in result["alerts"])
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
    document.build(story)
    buffer.seek(0)
    return row, buffer


@router.get("/verifications/{verification_id}/report")
def verification_report(verification_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row, buffer = _build_pdf(verification_id, user, db)
    return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="mediatrust-{row.id}.pdf"'})


@router.post("/verifications/{verification_id}/report/export")
def export_report_with_submitted_image(verification_id: uuid.UUID, file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = file.file.read(settings.max_upload_bytes + 1)
    filename = file.filename or ""
    file.file.close()
    try:
        facts = inspect_image(data, filename, settings.max_upload_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = db.get(Verification, verification_id)
    if not row or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Rapport introuvable")
    if facts.sha256 != row.result.get("sha256", {}).get("submitted"):
        raise HTTPException(status_code=409, detail="Le fichier transmis n'est pas celui de cette vérification")
    row, buffer = _build_pdf(verification_id, user, db, submitted_bytes=data)
    return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="mediatrust-{row.id}.pdf"'})
