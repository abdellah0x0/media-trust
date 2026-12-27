# Passation — volet sécurité (phase 9)

Destinataire : le membre de l'équipe chargé de la sécurité / DevSecOps.
Contexte : les phases 1 à 5 (MVP) étaient livrées. La phase 6 (évaluation et calibration de la détection de copies) est terminée, et la phase 8 (MLOps) est commencée : DVC, MLflow et registre de modèles. Les résultats sont dans [RESULTATS_DETECTION.md](RESULTATS_DETECTION.md) et les captures dans [../CAPTURES_ECRAN.md](../CAPTURES_ECRAN.md).

Ce document dit ce qui a changé dans le code, ce que cela implique pour la sécurité et ce qui reste à faire. Les constats S1 à S9 viennent de la revue initiale ; ils ne constituent pas un audit complet et sont à confirmer.

## 1. Ce qui a changé et vous concerne

| Changement | Fichiers | Impact sécurité |
|---|---|---|
| Recherche de candidats déplacée en SQL (pgvector + distance de Hamming en SQL) | `app/services/vision.py` | Les empreintes pHash/dHash sont validées (16 caractères hexadécimaux) avant d'entrer dans la requête, et les valeurs passent par des paramètres liés. Seul `SET LOCAL hnsw.ef_search` est interpolé, après conversion forcée en `int`. À garder ainsi. |
| Index HNSW sur `embeddings.vector::halfvec(2048)` | `alembic/versions/0004_hnsw_embedding_index.py` | Nécessite pgvector ≥ 0.7 (l'image Docker a la 1.0.0). La migration ne fait rien sur une version plus ancienne. Pas d'impact direct. |
| Règle de décision configurable (`any` / `fused`) et poids de fusion | `app/core/config.py`, `app/services/verification.py`, `app/api/contents.py` | Nouvelles variables d'environnement (§2). L'endpoint `search-similar` expose maintenant `perceptual_rule` et `thresholds_calibrated` : information non sensible. |
| La comparaison essaie aussi l'image en miroir | `app/services/comparison.py` | Quand le SSIM est inférieur à 0,9, une seconde passe ORB + SSIM tourne. Le coût CPU de `/verify` peut donc doubler, ce qui aggrave **S2** (déni de service sans limitation de débit). |
| Scripts d'évaluation, d'entraînement, de banc d'essai et de captures | `backend/evaluation/`, `backend/scripts/*.py`, `requirements-eval.txt` | Outils de développement uniquement : exclus de l'image Docker par `.dockerignore` et absents de `requirements.txt`. `prepare_eval_data` télécharge des images COCO depuis images.cocodataset.org. À inclure dans l'analyse des dépendances (`requirements-eval.txt` : torch, mlflow, dvc, playwright). |

## 2. Nouvelles variables d'environnement

Ajoutées à `.env.example`, avec leurs valeurs par défaut :

```
PERCEPTUAL_RULE=any          # any | fused
FUSION_WEIGHT_COSINE=0.70
FUSION_WEIGHT_PHASH=0.15
FUSION_WEIGHT_DHASH=0.15
FUSED_SCORE_THRESHOLD=0.90
THRESHOLDS_CALIBRATED=false
HNSW_EF_SEARCH=100
```

Les valeurs calibrées sont produites par `scripts/evaluate_detection.py`, dans `backend/reports/evaluation/run_*/calibration.env`. Elles ne sont pas secrètes, mais elles doivent passer par la même gestion de configuration que le reste : pas de valeur codée en dur dans les images.

## 3. Points découverts pendant le travail

1. **`ADMIN_EMAIL=admin@example.invalid` ne peut jamais s'inscrire.** `email-validator` refuse le domaine réservé `.invalid` (réponse 422). Avec la configuration par défaut, il n'existe donc aucun compte administrateur. Ce point est lié à **S1** (l'admin est celui qui s'inscrit en premier avec cette adresse). La correction recommandée est de créer l'admin par une commande CLI ou une étape d'initialisation, et non par l'inscription publique.
2. **Compte de démonstration dans la base Docker locale.** `scripts/take_screenshots.py` a créé `demo@example.com` (mot de passe par défaut `Demo-MediaTrust-2026`, passé en argument et visible dans le script) et a enregistré 3 images de test. À supprimer avant toute démonstration publique. En CI, passer `--password` depuis un secret.
3. **`.env` local.** Un fichier `.env` a été généré à la racine avec un `JWT_SECRET` et un mot de passe PostgreSQL aléatoires. Il est ignoré par Git et ne doit jamais être commité. Pour un déploiement réel, ces secrets doivent passer dans Docker secrets, Vault ou un KMS (**S3**).
4. **Interface MLflow sans authentification.** Elle a été lancée sur `127.0.0.1:5000` (base `backend/mlflow.db`, ignorée par Git). Elle ne doit jamais être exposée sur `0.0.0.0` ni derrière le proxy public. Pour la partager, prévoir un serveur MLflow avec authentification (`mlflow server --app-name basic-auth`) ou un accès par VPN.
5. **DVC sans remote.** Le corpus (`backend/data/`) et les modèles (`backend/models/`) sont versionnés par DVC mais ne sont pas encore poussés. Quand un remote MinIO/S3 sera ajouté, mettre les identifiants dans `.dvc/config.local` (non commité) ou dans des variables d'environnement, jamais dans `.dvc/config`.
6. **Licences des données.** Le corpus vient de COCO val2017 (images Flickr sous diverses licences Creative Commons). Il sert à l'évaluation interne seulement : ne pas le redistribuer dans le dépôt ni dans l'image.
7. **Index HNSW : performance, pas sécurité.** Sur des vecteurs synthétiques aléatoires, HNSW n'apporte rien : rappel faible et construction lente (voir RESULTATS_DETECTION.md §5). Ce n'est pas une question de sécurité, mais un index absent ou mal réglé rend `/verify` plus lent, ce qui compte pour le déni de service.

## 4. Constats de la revue initiale (toujours ouverts)

| # | Constat | Où | Priorité |
|---|---|---|---|
| S1 | Le rôle admin revient à quiconque s'inscrit en premier avec `ADMIN_EMAIL` ; l'e-mail n'est jamais vérifié. | `api/auth.py` | Haute |
| S2 | Aucune limitation de débit sur `/auth/login`, `/auth/register` ni `/verify` (ResNet + OpenCV par requête, et maintenant une seconde passe miroir). | `api/auth.py`, `api/verifications.py` | Haute |
| S3 | Les clés Ed25519 et de tatouage sont des fichiers PEM en clair dans un volume ; il n'y a ni KMS ni procédure de rotation ou de sauvegarde. | `services/keys.py`, `docker-compose.yml` | Haute |
| S4 | Le JWT est dans `localStorage` ; pas de refresh, pas de révocation, pas de claims `iss`/`aud`. | `frontend/src/App.tsx`, `core/security.py` | Moyenne |
| S5 | Les conteneurs tournent en root, les ports sont publiés sur 0.0.0.0, le frontend tourne avec le serveur de dev Vite, et il n'y a pas de TLS. | Dockerfiles, `docker-compose.yml` | Moyenne |
| S6 | `/verify` cherche dans le contenu de tous les utilisateurs : vérifier quelles métadonnées du candidat sont renvoyées à un non-propriétaire. | `services/verification.py` | Moyenne |
| S7 | Dépendances en plages de versions, sans fichier de verrouillage ; outils de test présents dans l'image de production ; aucun scan. | `requirements*.txt`, `package.json` | Moyenne |
| S8 | Pas d'en-têtes de sécurité, Swagger public, URL de base de données par défaut dans `config.py`. | `main.py`, `core/config.py` | Basse |
| S9 | Analyse d'images non fiables (Pillow/OpenCV) : bombes de décompression et fichiers malformés à fuzzer. | `services/image_ingest.py` | Basse |

## 5. Livrables attendus (phase 9)

- Un modèle de menaces (STRIDE) : actifs, frontières de confiance, profils d'attaquants, risques et mesures.
- La correction de S1 à S9, ou l'acceptation documentée du risque, avec un test de régression pour chacun.
- Une chaîne CI/CD sécurisée :
  - lint, pytest et build du frontend ;
  - Bandit et Semgrep ;
  - pip-audit (sur `requirements.txt` **et** `requirements-eval.txt`) et npm audit ;
  - gitleaks, Trivy et un SBOM.
- La gestion des clés : coffre à secrets, rotation, sauvegarde. Attention : perdre la clé de tatouage rend les anciens tatouages illisibles.
- Un déploiement durci :
  - conteneurs non root ;
  - build de production du frontend servi par Nginx ;
  - TLS et en-têtes de sécurité ;
  - Swagger fermé en production.
- Un journal d'audit en ajout seul et une vérification planifiée de l'intégrité du registre.
- Un rapport de tests : scan OWASP ZAP, fuzzing des uploads, tests de contrôle d'accès entre utilisateurs.

## 6. Ce que l'équipe ML fournit pour la CI

- `cd backend && python -m pytest -q` : 79 tests passent et 2 sont ignorés en local (les tests PostgreSQL ont besoin de `TEST_DATABASE_URL`) ; 80 tests passent dans Docker.
- `dvc repro` (dans `backend/`) relance tout le pipeline : préparation → empreintes → évaluation → entraînement. Ce job est lourd (CPU, environ 1 h ; téléchargement COCO) et convient à une CI planifiée, pas à chaque PR.
- La porte de promotion d'un modèle existe déjà dans `train_projection.py` : gain de rappel ≥ 1 point sur val à FPR fixé, sinon le modèle reste en alias `candidate` dans le registre MLflow.

## 7. Comment lancer la pile

```
docker compose up -d --build      # API :8000, frontend :5173, PostgreSQL + pgvector
cd backend && alembic upgrade head
```

Adresses locales : application http://localhost:5173, Swagger http://localhost:8000/docs, santé http://localhost:8000/api/health, MLflow (local uniquement) http://127.0.0.1:5000.
