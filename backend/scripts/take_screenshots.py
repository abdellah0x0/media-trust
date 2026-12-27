from __future__ import annotations

import argparse
import csv
import json
import secrets
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright


def api(url: str, payload: dict | None = None, token: str | None = None, form: bytes | None = None,
        content_type: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = form
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.loads(response.read() or b"{}")


def multipart(fields: dict, file_field: str, path: Path) -> tuple[bytes, str]:
    boundary = "----mediatrust" + secrets.token_hex(8)
    parts = []
    for key, value in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{path.name}\"\r\n"
                 f"Content-Type: {mime}\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def shot(page, out: Path, name: str, captions: list, caption: str, full: bool = True, wait: float = 2.5):
    time.sleep(wait)
    page.screenshot(path=str(out / f"{name}.png"), full_page=full)
    captions.append((name, caption))
    print(f"capture: {name}")


def mlflow_shots(page, base: str, out: Path, captions: list):
    experiments = api(f"{base}/api/2.0/mlflow/experiments/search", {"max_results": 50}).get("experiments", [])
    by_name = {e["name"]: e["experiment_id"] for e in experiments}
    page.goto(f"{base}/#/experiments")
    page.wait_for_load_state("networkidle")
    shot(page, out, "mlflow_01_experiences", captions, "MLflow : liste des expériences")

    plan = [("mediatrust-copy-detection", "évaluation et calibration de la détection de copies"),
            ("mediatrust-embedding-training", "entraînement de la tête de projection"),
            ("mediatrust-search-benchmark", "banc d'essai de la recherche (pgvector)")]
    index = 2
    for name, label in plan:
        if name not in by_name:
            print(f"expérience absente: {name}")
            continue
        eid = by_name[name]
        runs = api(f"{base}/api/2.0/mlflow/runs/search", {"experiment_ids": [eid], "max_results": 5,
                                                          "order_by": ["attributes.start_time DESC"]}).get("runs", [])
        page.goto(f"{base}/#/experiments/{eid}")
        page.wait_for_load_state("networkidle")
        shot(page, out, f"mlflow_{index:02d}_{name}_runs", captions, f"MLflow : exécutions — {label}")
        index += 1
        if not runs:
            continue
        rid = runs[0]["info"]["run_id"]
        page.goto(f"{base}/#/experiments/{eid}/runs/{rid}")
        page.wait_for_load_state("networkidle")
        shot(page, out, f"mlflow_{index:02d}_{name}_parametres_metriques", captions,
             f"MLflow : paramètres et métriques — {label}")
        index += 1
        page.goto(f"{base}/#/experiments/{eid}/runs/{rid}/model-metrics")
        page.wait_for_load_state("networkidle")
        shot(page, out, f"mlflow_{index:02d}_{name}_graphiques", captions, f"MLflow : graphiques des métriques — {label}",
             wait=4)
        index += 1
        page.goto(f"{base}/#/experiments/{eid}/runs/{rid}/artifacts")
        page.wait_for_load_state("networkidle")
        time.sleep(2)
        for artifact in ("roc_test.png", "recall_per_family.png", "training_curve.png"):
            locator = page.get_by_text(artifact, exact=True)
            if locator.count():
                locator.first.click()
                shot(page, out, f"mlflow_{index:02d}_{name}_{artifact.removesuffix('.png')}", captions,
                     f"MLflow : artefact {artifact} — {label}", wait=3)
                index += 1

    page.goto(f"{base}/#/models")
    page.wait_for_load_state("networkidle")
    shot(page, out, f"mlflow_{index:02d}_registre_modeles", captions, "MLflow : registre de modèles")
    index += 1
    page.goto(f"{base}/#/models/mediatrust-embedding-projection")
    page.wait_for_load_state("networkidle")
    shot(page, out, f"mlflow_{index:02d}_modele_versions", captions,
         "MLflow : versions et alias du modèle mediatrust-embedding-projection")


def app_shots(page, frontend: str, api_base: str, data: Path, out: Path, captions: list, email: str, password: str):
    page.goto(frontend)
    page.wait_for_load_state("networkidle")
    shot(page, out, "app_01_connexion", captions, "Application : écran de connexion", full=False)

    try:
        api(f"{api_base}/auth/register", {"email": email, "password": password})
    except Exception:
        pass  # account already exists
    body = f"username={urllib.request.quote(email)}&password={urllib.request.quote(password)}".encode()
    token = api(f"{api_base}/auth/login", form=body, content_type="application/x-www-form-urlencoded")["access_token"]

    with (data / "queries.csv").open(encoding="utf-8") as stream:
        queries = list(csv.DictReader(stream))
    references = [q for q in queries if q["label"] == "exact" and q["split"] == "test"][:3]
    for i, ref in enumerate(references):
        form, ctype = multipart({"title": f"Photo de démonstration {i + 1}", "declared_author": "Équipe MediaTrust",
                                 "license": "CC BY 2.0 (COCO)", "description": "Image COCO val2017 utilisée pour la démo"},
                                "file", Path(ref["path"]))
        try:
            api(f"{api_base}/contents/register", form=form, content_type=ctype, token=token)
        except Exception as exc:
            print(f"enregistrement ignoré ({exc})")

    page.evaluate(f"localStorage.setItem('token', {json.dumps(token)})")
    page.goto(frontend)
    page.wait_for_load_state("networkidle")
    shot(page, out, "app_02_tableau_de_bord", captions, "Application : tableau de bord")
    page.get_by_text("Enregistrer une image", exact=True).first.click()
    shot(page, out, "app_03_enregistrement", captions, "Application : formulaire d'enregistrement")
    page.get_by_text("Mes contenus", exact=True).first.click()
    shot(page, out, "app_04_mes_contenus", captions, "Application : contenus enregistrés")

    if references:
        source = references[0]["source_id"]
        for transform, label in (("combo_crop_jpeg_resize", "copie transformée (recadrage + JPEG + redimensionnement)"),
                                 ("screenshot_60", "capture d'écran simulée")):
            variant = next((q for q in queries if q["source_id"] == source and q["transform"] == transform), None)
            if not variant:
                continue
            page.get_by_text("Vérifier une image", exact=True).first.click()
            time.sleep(1)
            page.set_input_files("#image-file", variant["path"])
            page.locator("form.verify-layout button.primary").click()
            page.wait_for_selector(".verdict-badge", timeout=180000)
            shot(page, out, f"app_05_verification_{transform}", captions, f"Application : rapport de vérification — {label}")
        page.get_by_text("Vérifier une image", exact=True).first.click()
        time.sleep(1)
        page.set_input_files("#image-file", references[0]["path"])
        page.locator("form.verify-layout button.primary").click()
        page.wait_for_selector(".verdict-badge", timeout=180000)
        shot(page, out, "app_06_verification_copie_fidele", captions, "Application : rapport — copie fidèle")
        unknown = next((q for q in queries if q["label"] == "negative" and q["split"] == "test"), None)
        if unknown:
            page.get_by_text("Vérifier une image", exact=True).first.click()
            time.sleep(1)
            page.set_input_files("#image-file", unknown["path"])
            page.locator("form.verify-layout button.primary").click()
            page.wait_for_selector(".verdict-badge", timeout=180000)
            shot(page, out, "app_07_verification_inconnue", captions, "Application : rapport — contenu inconnu")
    page.get_by_text("Historique", exact=True).first.click()
    shot(page, out, "app_08_historique", captions, "Application : historique des vérifications")
    page.goto(api_base.removesuffix("/api") + "/docs")
    page.wait_for_load_state("networkidle")
    shot(page, out, "app_09_swagger", captions, "API : documentation Swagger")


def main():
    parser = argparse.ArgumentParser(description="Captures d'écran de MLflow et de l'application.")
    parser.add_argument("--mlflow", default="http://127.0.0.1:5000")
    parser.add_argument("--frontend", default="http://localhost:5173")
    parser.add_argument("--api", default="http://localhost:8000/api")
    parser.add_argument("--data", type=Path, default=Path("data/evaluation"))
    parser.add_argument("--out", type=Path, default=Path("../docs/screenshots"))
    parser.add_argument("--email", default="demo@example.com")
    parser.add_argument("--password", default="Demo-MediaTrust-2026")
    parser.add_argument("--only", choices=["mlflow", "app"], default=None)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    captions: list[tuple[str, str]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page.set_default_timeout(240000)  # Vite dev server is slow to serve modules under load
        page.set_default_navigation_timeout(240000)
        if args.only in (None, "mlflow"):
            mlflow_shots(page, args.mlflow, args.out, captions)
        if args.only in (None, "app"):
            app_shots(page, args.frontend, args.api, args.data, args.out, captions, args.email, args.password)
        browser.close()
    index = args.out / "captions.json"
    previous = json.loads(index.read_text(encoding="utf-8")) if index.exists() else []
    fresh = {name for name, _ in captions}
    merged = sorted([c for c in previous if c[0] not in fresh] + captions, key=lambda c: c[0])
    index.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(args.out, merged, args)


def write_markdown(out: Path, captions: list, args) -> None:
    """Gallery file next to the repository root, grouped by source."""
    groups = {"mlflow": ("Suivi des expériences — MLflow", args.mlflow),
              "app": ("Application MediaTrust", args.frontend)}
    target = out.parent.parent / "CAPTURES_ECRAN.md"
    relative = out.resolve().relative_to(target.parent.resolve()).as_posix()
    lines = ["# Captures d'écran — MLflow et application", "",
             f"Générées automatiquement par `backend/scripts/take_screenshots.py` le "
             f"{time.strftime('%Y-%m-%d %H:%M')} à partir des exécutions réelles.", ""]
    for prefix, (title, url) in groups.items():
        items = [(n, c) for n, c in captions if n.startswith(prefix)]
        if not items:
            continue
        lines += [f"## {title}", "", f"Source : {url}", ""]
        for name, caption in items:
            lines += [f"### {caption}", "", f"![{caption}]({relative}/{name}.png)", ""]
    target.write_text("\n".join(lines), encoding="utf-8")
    print(f"Galerie: {target}")


if __name__ == "__main__":
    main()
