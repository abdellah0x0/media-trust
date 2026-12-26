# MediaTrust — Guide de continuation

## 1. Où commencer

Lire [ETAT_DU_PROJET.md](ETAT_DU_PROJET.md), puis [PLAN.md](PLAN.md).
Les phases 1 à 5 existent dans le dépôt. Le responsable a validé la phase 5.
Les phases 6 à 10 ci-dessous restent à réaliser par les collègues. Aucun code
nouveau pour ces phases n’est livré avec cette documentation.

## 2. Installer sous Windows

Prérequis

- Windows avec PowerShell et Docker Desktop en mode conteneurs Linux.
- Accès réseau au premier démarrage pour les images Docker, dépendances et
  poids préentraînés de ResNet50.
- Espace disque disponible pour les images et volumes Docker.
- Un navigateur pour l’interface et Swagger.

Ouvrir Docker Desktop et attendre le démarrage de son moteur. Dans PowerShell,
se placer dans le dossier du dépôt. Adapter le chemin si nécessaire.

```powershell
cd "C:\chemin\vers\MediaTrust"
docker version
docker compose version
```

### Préparer la configuration

Si `.env` n’existe pas, copier le modèle.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Remplacer les valeurs fictives `CHANGE_ME` par les valeurs propres à
l’environnement avant le démarrage. Le secret JWT doit comporter au moins
32 caractères. `ADMIN_EMAIL` désigne l’adresse qui recevra le rôle
administrateur à l’inscription. Ne pas partager le fichier `.env`.
Le modèle `.env.example` ne contient que des valeurs d’exemple.

Pour une base Docker déjà utilisée, conserver les paramètres correspondant
à cette base. Une modification de `POSTGRES_PASSWORD` dans le fichier ne
change pas automatiquement le mot de passe d’une base déjà initialisée.

### Démarrer

```powershell
docker compose up -d --build
docker compose ps
```

Le premier démarrage peut être long. Ouvrir
[l’interface](http://localhost:5173),
[Swagger](http://localhost:8000/docs) et
[la santé de l’API](http://localhost:8000/api/health).
La santé répond normalement avec `{"status":"ok"}` lorsque l’API est prête.

### Arrêter et consulter les journaux

```powershell
docker compose logs --tail 100 api
docker compose logs --tail 100 frontend
docker compose logs -f api
docker compose stop
docker compose start
```

Ctrl+C quitte l’affichage continu des journaux. Pour retirer les conteneurs
du projet en conservant les volumes, utiliser `docker compose down`.
Pour les recréer, utiliser `docker compose up -d`. Éviter l’option
`down -v` si les données doivent être conservées.

## 3. Vérifier le fonctionnement

```powershell
docker compose exec api python -m pytest -q
docker compose run --rm --no-deps frontend npm run build
```

Le dernier essai communiqué par l’utilisateur indiquait 28 tests réussis
et un avertissement Starlette. Le build frontend a également réussi dans
Docker. Ces commandes permettent de vérifier la version courante à nouveau.

Dans l’interface, créer un compte, enregistrer une image JPEG ou PNG,
consulter son détail puis vérifier le fichier original. Vérifier ensuite une
variante et une image sans rapport. Consulter l’historique et essayer le PDF.
Les résultats de similarité dépendent des images et des seuils provisoires.

## 4. Comprendre l’architecture

```mermaid
flowchart LR
  U[Navigateur] --> F[React / Vite]
  F --> A[FastAPI]
  A --> D[(PostgreSQL / pgvector)]
  A --> V[ResNet50 / OpenCV]
  A --> S[(Fichiers locaux)]
```

| Emplacement | Rôle |
|---|---|
| `frontend/src/` | Interface, formulaires, pages et styles |
| `backend/app/api/` | Routes HTTP |
| `backend/app/services/` | Traitement des images, recherche, preuves et comparaison |
| `backend/app/models/` | Modèles SQLAlchemy |
| `backend/alembic/` | Migrations de la base |
| `backend/scripts/` | Rattrapage des contenus et génération de variantes |
| `backend/tests/` | Tests automatisés |
| `docker-compose.yml` | Services et volumes |

### Données et API

Les tables sont `users`, `contents`, `fingerprints`, `embeddings`,
`manifests`, `registry_entries` et `verifications`. Un contenu est lié à
son propriétaire, ses empreintes, son embedding et ses preuves.

| Routes sous `/api` | Usage |
|---|---|
| `/auth/register`, `/auth/login`, `/auth/me` | Compte et session |
| `/contents/register`, `/contents`, `/contents/{id}` | Enregistrement et consultation |
| `/contents/{id}/original`, `/contents/{id}/protected`, `/contents/{id}/certificate` | Fichiers et certificat |
| `/contents/search-similar` | Recherche dans la collection |
| `/verify`, `/verifications` | Analyse et historique |
| `/verifications/{id}/report` | Rapport PDF |
| `/dashboard/stats`, `/admin/overview`, `/registry/integrity` | Statistiques et administration |
| `/health` | Santé HTTP |

Swagger décrit les paramètres exacts et les réponses de chaque route.

### Volumes et continuité

Compose conserve `postgres_data` pour la base, `media_storage` pour les
images, `model_cache` pour les poids et `key_storage` pour les clés de
signature et de tatouage. Les sauvegardes doivent être gérées par le
responsable désigné, avec un accès limité. Préserver ensemble la base,
les fichiers et les clés nécessaires aux anciens contenus. Ne pas publier
les clés ou les fichiers `.env`.

## 5. Suite du travail

Chaque phase commence par une proposition soumise à l’équipe. Les critères
ci-dessous sont des propositions d’acceptation, à confirmer avant réalisation.

### Phase 6 — Évaluation de la détection

Lire `vision.py`, `comparison.py` et `verification.py`. Définir le corpus
autorisé, la séparation par source, les transformations et les négatifs.
Prévoir des mesures de rappel, faux rapprochements, précision et latence.
Documenter les seuils retenus sur validation et les résultats sur test.
Les objectifs indicatifs du cahier sont un rappel supérieur à 90 % et moins
de 1 % de faux rapprochements. Vérifier les effectifs et l’incertitude.
Le code de cette phase reste à créer dans `backend/scripts/`.

Prompt prêt à l’emploi

> Lis les deux documents de transmission et le code de vision. Propose un plan
> de phase 6 avec corpus, licences, séparation par source, métriques et critères
> d’acceptation. Attends ma validation avant de coder. N’invente aucun résultat.

### Phase 7 — Tatouage DWT-DCT

Partir du module `backend/app/services/watermark.py` et des résultats de
phase 6. Définir une version expérimentale, la correction d’erreurs attendue
et la compatibilité avec les contenus existants. Prévoir une comparaison
documentée de qualité visuelle et de récupération sur des transformations
autorisées. Faire valider les résultats avant toute adoption.

Prompt prêt à l’emploi

> Prépare une proposition de phase 7 pour comparer le tatouage DCT actuel
> avec une version DWT-DCT. Décris les interfaces, les mesures prévues,
> les limites et les critères d’acceptation. Attends la validation.

### Phase 8 — MLOps

Définir les versions du corpus, des modèles et des embeddings. Prévoir
le suivi des expériences avec MLflow et DVC, une fiche de modèle et une
décision de qualité documentée avant promotion. Décrire la migration
des embeddings lorsqu’un modèle change. Les fichiers de configuration
et pipelines restent à définir dans cette phase.

Prompt prêt à l’emploi

> Propose le plan MLOps de MediaTrust avec MLflow, DVC, versionnage,
> fiche de modèle et critères de qualité. Décris les livrables et la
> migration des embeddings. Attends ma validation.

### Phase 9 — DevSecOps

Faire définir le périmètre et les procédures par les responsables habilités.
Les livrables attendus portent sur la livraison, les analyses, la gestion
des clés, l’audit et la modélisation des menaces. Les décisions et validations
doivent être consignées par l’équipe responsable. Aucun pipeline de cette
phase n’est fourni dans le dépôt.

Prompt de coordination prêt à l’emploi

> Prépare une fiche de cadrage de phase 9 à faire valider par les responsables.
> Liste les livrables attendus, les responsables, les échéances et les preuves
> d’approbation. Signale les décisions encore ouvertes.

### Phase 10 — Vidéo, MinIO et supervision

Définir les formats et limites vidéo, les parcours de stockage et les
indicateurs opérationnels. Prévoir une migration des fichiers locaux,
des essais de reprise et une démonstration en environnement distinct.
Les modules vidéo et MinIO restent à créer.

Prompt prêt à l’emploi

> Propose un plan de phase 10 pour la vidéo, MinIO et la supervision.
> Décris les contrats API, les fichiers concernés, la migration, les
> critères de vérification et les limites. Attends ma validation.

## 6. Erreurs fréquentes

| Symptôme | Vérification |
|---|---|
| Docker inaccessible | Vérifier que Docker Desktop est démarré avec `docker version` |
| Port 5173 ou 8000 indisponible | Consulter `docker compose ps` et les journaux du service |
| Interface inaccessible | Lire `docker compose logs --tail 100 frontend` |
| API inaccessible | Lire `docker compose logs --tail 100 api`, vérifier l’état de `db` |
| `ReadTimeoutError` de pip | Vérifier la connexion au registre Python, puis relancer `docker compose build api` ; le Dockerfile prévoit des délais et plusieurs tentatives |
| Démarrage long | Consulter les logs API, notamment le chargement initial de ResNet50 |
| Import Python `app` introuvable dans Pytest | Utiliser `docker compose exec api python -m pytest -q` |
| Erreur de migration | Conserver les volumes et transmettre les journaux à l’équipe |
| Résultat `UNKNOWN` | Lire les détails du rapport et les limites des seuils |

## 7. Préparer la remise

Prévoir une démonstration courte, un rapport avec les résultats réellement
obtenus et une présentation de dix minutes. Utiliser des images dont les
droits d’usage sont connus. Présenter les limites de la ressemblance visuelle
et du caractère déclaratif de l’auteur. Le cahier des charges joint détaille
les livrables attendus pour les phases suivantes.
