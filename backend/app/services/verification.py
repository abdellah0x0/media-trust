from __future__ import annotations

import base64
import hashlib
import uuid
from pathlib import Path

from sqlalchemy import or_, select

from app.core.config import settings
from app.models import Content, Fingerprint, Manifest, RegistryEntry
from app.services.comparison import compare_images
from app.services.manifests import check_registry_integrity, verify_content_files, verify_signature
from app.services.vision import find_similar, fused_score, hamming_hex
from app.services.watermark import extract_watermark


def _read_stored(path_value: str | None) -> bytes | None:
    if not path_value:
        return None
    root = Path(settings.storage_root).resolve()
    path = Path(path_value).resolve()
    if root not in path.parents:
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def perceptual_match(candidate: dict) -> bool:
    """Fingerprint/embedding support for a candidate, per the configured rule.

    ``any`` (historical): one signal above its own threshold is enough.
    ``fused``: the fused similarity score must reach the calibrated threshold
    (the evaluation shows which rule keeps false matches under the target).
    """
    if settings.perceptual_rule == "fused":
        if candidate["phash_hamming_distance"] is None or candidate["dhash_hamming_distance"] is None:
            return False
        return fused_score(candidate["cosine_similarity"], candidate["phash_hamming_distance"],
                           candidate["dhash_hamming_distance"]) >= settings.fused_score_threshold
    return (candidate["phash_hamming_distance"] is not None
            and candidate["phash_hamming_distance"] <= settings.phash_hamming_threshold
            or candidate["dhash_hamming_distance"] is not None
            and candidate["dhash_hamming_distance"] <= settings.dhash_hamming_threshold
            or candidate["cosine_similarity"] >= settings.embedding_similarity_threshold)


def _rank_entry(candidate: dict | None) -> dict:
    return candidate or {"cosine_similarity": 0.0, "similarity_score": 0.0,
                         "phash_hamming_distance": 64, "dhash_hamming_distance": 64}


def analyze_image(db, submitted: bytes, facts, keys, embedding_service, user_id: uuid.UUID) -> tuple[dict, dict, bytes | None]:
    submitted_sha = facts.sha256
    exact_rows = db.scalars(select(Content).where(or_(Content.sha256 == submitted_sha, Content.protected_sha256 == submitted_sha))).all()
    is_exact = bool(exact_rows)
    extracted = extract_watermark(submitted, keys.watermark_key)

    ranked_by_id: dict[str, dict] = {}
    if not is_exact:
        vector = embedding_service.extract(submitted)
        ranked = find_similar(
            db, vector, facts.phash, facts.dhash, owner_id=None, top_k=5,
            candidate_pool=settings.embedding_candidate_pool,
        )
        ranked_by_id = {item["content_id"]: item for item in ranked}

    candidates: dict[uuid.UUID, str] = {content.id: "exact_sha256" for content in exact_rows}
    if extracted["recognized"] and extracted["watermark_id"]:
        watermark_content = db.scalar(select(Content).where(Content.watermark_id == extracted["watermark_id"]))
        if watermark_content:
            candidates.setdefault(watermark_content.id, "watermark")
    for content_id in ranked_by_id:
        parsed_id = uuid.UUID(content_id)
        candidates.setdefault(parsed_id, "perceptual_or_embedding")

    if not candidates:
        alerts = (["Tatouage reconnu, mais son identifiant ne correspond à aucune entrée du registre."]
                  if extracted["recognized"] else [])
        result = {
            "verdict": "UNKNOWN", "author": None, "registered_at": None,
            "similarity_score": 0.0, "sha256": {"submitted": submitted_sha, "match": False},
            "watermark": extracted, "signature_valid": None, "registry_integrity": None,
            "original_image_available": False, "submitted_image_retained": False,
            "difference_map_available": False,
            "explanation": "Aucun candidat fiable n'a été trouvé. UNKNOWN signifie sans correspondance fiable, pas falsifié.",
            "alerts": alerts, "candidates": [],
        }
        return result, result.copy(), None

    registry = check_registry_integrity(db)
    records = db.scalars(select(Content).where(Content.id.in_(list(candidates)))).all()
    ranked_all = ranked_by_id
    comparisons = []
    heatmaps_by_id = {}
    all_alerts: list[str] = []
    for content in records:
        reason = candidates[content.id]
        ranked_candidate = _rank_entry(ranked_all.get(str(content.id)))
        exact_original = submitted_sha == content.sha256
        exact_protected = submitted_sha == content.protected_sha256
        fingerprint = db.scalar(select(Fingerprint).where(Fingerprint.content_id == content.id))
        manifest = db.scalar(select(Manifest).where(Manifest.content_id == content.id))
        entry = db.scalar(select(RegistryEntry).where(RegistryEntry.content_id == content.id))
        signature_valid = bool(manifest and verify_signature(manifest))
        file_state = verify_content_files(content, settings.storage_root)
        entry_issues = [p for p in registry["problems"] if entry and p["entry_id"] == entry.id]
        registry_valid = bool(registry["valid"] and entry and not entry_issues)
        source_bytes = _read_stored(content.original_path)
        comparison = None
        map_bytes = None
        if source_bytes is not None:
            try:
                compared = compare_images(source_bytes, submitted)
                map_bytes = compared.pop("difference_map")
                comparison = compared
            except Exception:
                all_alerts.append(f"Comparaison visuelle impossible pour le candidat {content.id}.")
        else:
            all_alerts.append(f"Original indisponible pour le candidat {content.id}.")
        if map_bytes is not None:
            heatmaps_by_id[str(content.id)] = map_bytes
        p_hamming = hamming_hex(facts.phash, fingerprint.phash) if fingerprint else None
        d_hamming = hamming_hex(facts.dhash, fingerprint.dhash) if fingerprint else None

        alerts = []
        if not signature_valid:
            alerts.append("Signature du manifeste absente ou invalide.")
        if not registry_valid:
            alerts.append("Intégrité du registre invalide ou entrée absente.")
        if not file_state["original_sha256_valid"] or not file_state["protected_sha256_valid"]:
            alerts.append("Le hachage d'un fichier enregistré ne correspond pas au manifeste.")
        if reason == "exact_sha256" and (not signature_valid or not registry_valid or not all(file_state.values())):
            alerts.append("Fichier exact avec preuves contradictoires ou invalides.")
        if reason == "watermark" and comparison and comparison["ssim"] < settings.ssim_transformed_threshold:
            alerts.append("Tatouage reconnu, mais cohérence visuelle sous le seuil configuré.")
        if (reason != "exact_sha256" and (reason == "watermark"
                or p_hamming is not None and p_hamming <= settings.phash_hamming_threshold
                or d_hamming is not None and d_hamming <= settings.dhash_hamming_threshold)
                and comparison and comparison["ssim"] < settings.ssim_transformed_threshold):
            alerts.append("Empreintes compatibles, mais cohérence visuelle contradictoire.")
        if (ranked_candidate["cosine_similarity"] >= settings.embedding_similarity_threshold
                and ranked_candidate["phash_hamming_distance"] > settings.phash_hamming_threshold
                and ranked_candidate["dhash_hamming_distance"] > settings.dhash_hamming_threshold
                and comparison and comparison["ssim"] < settings.ssim_transformed_threshold):
            alerts.append("Résultats IA et empreintes perceptuelles contradictoires.")
        all_alerts.extend(alerts)
        comparisons.append({
            "content": {
                "id": str(content.id), "title": content.title,
                "declared_author": content.declared_author,
                "created_at": content.created_at.isoformat() if content.created_at else None,
                "sha256": content.sha256,
            },
            "original_image_accessible": content.owner_id == user_id and source_bytes is not None,
            "reason": reason,
            "watermark_id_matches": bool(extracted["recognized"] and content.watermark_id == extracted["watermark_id"]),
            "exact_original": exact_original, "exact_protected": exact_protected,
            "similarity_score": 1.0 if exact_original or exact_protected else ranked_candidate["similarity_score"],
            "cosine_similarity": ranked_candidate["cosine_similarity"],
            "phash_hamming_distance": p_hamming,
            "dhash_hamming_distance": d_hamming,
            "signature_valid": signature_valid, "registry_integrity": registry_valid,
            "files": file_state, "ssim": comparison["ssim"] if comparison else None,
            "alignment": comparison["alignment"] if comparison else None,
            "alerts": alerts,
        })
    comparisons.sort(key=lambda item: (item["reason"] == "exact_sha256", item["ssim"] or 0, item["similarity_score"]), reverse=True)
    best = comparisons[0]
    heatmap_bytes = heatmaps_by_id.get(best["content"]["id"])
    if extracted["recognized"] and not any(item["watermark_id_matches"] for item in comparisons):
        all_alerts.append("Tatouage reconnu, mais identifiant et candidat détecté sont contradictoires.")
    exact_valid = (best["reason"] == "exact_sha256" and (best["exact_original"] or best["exact_protected"])
                   and best["signature_valid"] and best["registry_integrity"]
                   and all(best["files"].values()))
    perceptual_support = best["reason"] == "watermark" or perceptual_match(best)
    visual_support = best["ssim"] is not None and best["ssim"] >= settings.ssim_transformed_threshold
    if exact_valid:
        verdict = "AUTHENTIC"
        explanation = "Le fichier est identique à l'original ou à la version protégée enregistrée; la signature, les fichiers et le registre sont valides."
    elif best["reason"] == "exact_sha256":
        verdict = "UNKNOWN"
        explanation = "Un fichier identique est référencé, mais ses preuves ne sont pas toutes valides; MediaTrust ne peut pas l'authentifier."
    elif perceptual_support and visual_support:
        verdict = "TRANSFORMED_COPY"
        explanation = "Un candidat présente des empreintes ou un tatouage compatibles et une cohérence visuelle élevée après alignement. C'est une copie probable, pas une conclusion juridique."
    else:
        verdict = "UNKNOWN"
        explanation = "Des candidats ont été examinés, mais les preuves disponibles ne suffisent pas à établir une copie fiable. UNKNOWN ne signifie pas falsifié."

    candidate = best["content"]
    report = {
        "verdict": verdict,
        "author": candidate["declared_author"], "registered_at": candidate["created_at"],
        "similarity_score": best["similarity_score"],
        "sha256": {"submitted": submitted_sha, "match": bool(best["exact_original"] or best["exact_protected"]),
                   "matched_version": "original" if best["exact_original"] else "protected" if best["exact_protected"] else None,
                   "registered_original": best["content"]["sha256"]},
        "watermark": extracted,
        "signature_valid": best["signature_valid"], "registry_integrity": best["registry_integrity"],
        "matched_content": candidate,
        "original_image_accessible": best["original_image_accessible"],
        "comparison": {"ssim": best["ssim"], "alignment": best["alignment"],
                       "heatmap_available": heatmap_bytes is not None},
        "original_image_available": bool(_read_stored(db.get(Content, uuid.UUID(candidate["id"])).original_path)),
        "submitted_image_retained": False,
        "explanation": explanation,
        "alerts": list(dict.fromkeys(all_alerts)),
        "candidates": comparisons,
    }
    persisted = {key: value for key, value in report.items() if key != "comparison"}
    persisted["comparison"] = report["comparison"] | {"heatmap_path": None}
    if heatmap_bytes:
        persisted["comparison"]["heatmap_path"] = f"reports/{user_id}/{uuid.uuid4()}.png"
    return report, persisted, heatmap_bytes


def store_heatmap(relative_path: str | None, heatmap: bytes) -> str | None:
    if not relative_path:
        return None
    root = Path(settings.storage_root).resolve()
    path = (root / relative_path).resolve()
    if root not in path.parents:
        raise ValueError("Chemin de carte de différences invalide")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_bytes(heatmap)
    return str(path)
