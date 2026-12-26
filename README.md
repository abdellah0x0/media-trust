# MediaTrust

MVP MediaTrust : architecture, authentification, enregistrement, recherche visuelle, protection, tracabilite et verification d?images (phases 1 a 5).

## Architecture

Application modulaire à déploiement simple : React + TypeScript + Vite pour le client, FastAPI pour l'API REST, PostgreSQL 16 avec l'extension pgvector, SQLAlchemy 2 et migrations Alembic. Le stockage local est un volume privé du backend. L'API expose Swagger sur `/docs`.

```mermaid
flowchart LR
  U[Utilisateur] --> FE[React + Vite]
  FE -->|REST avec JWT| API[FastAPI]
  API --> DB[(PostgreSQL + pgvector)]
  API --> FS[(Volume de fichiers privé)]
  API -. phases ultérieures .-> CV[ResNet50 / OpenCV]
  API --> MIG[Alembic]
  MIG --> DB
```

## Démarrage avec Docker

1. Copier `.env.example` vers `.env`.
2. Définir un `POSTGRES_PASSWORD` robuste et un `JWT_SECRET_KEY` aléatoire d'au moins 32 caractères.
3. `docker compose up --build`
4. Ouvrir [http://localhost:5173](http://localhost:5173), Swagger est sur [http://localhost:8000/docs](http://localhost:8000/docs).

L'API attend une base disponible et exécute `alembic upgrade head` au démarrage. `/api/health` fournit le contrôle de vie HTTP.

## Développement local de l'API

Depuis `backend`, créer un environnement virtuel, installer `requirements.txt`, fournir les variables de `.env.example`, démarrer PostgreSQL/pgvector puis lancer `alembic upgrade head` et `uvicorn app.main:app --reload`. Pour le client, depuis `frontend`, lancer `npm install` puis `npm run dev` et définir `VITE_API_URL` si l'API n'est pas sur localhost:8000.

## Authentification et rôles

- `POST /api/auth/register` : JSON `{ "email": "...", "password": "..." }`, mot de passe de 12 caractères minimum.
- `POST /api/auth/login` : formulaire OAuth2 (`username`, `password`), retourne un JWT bearer.
- `GET /api/auth/me` : profil courant, avec `Authorization: Bearer <token>`.
- `GET /api/health` : santé HTTP.
- `POST /api/contents/register` : multipart (`file`, `title`, `declared_author`, `description`, `license`, `declared_creation_date` ISO 8601), JWT requis; JPG/JPEG/PNG, maximum 15 Mo.
- `GET /api/contents` et `GET /api/contents/{id}` : contenus du compte authentifie.
- `GET /api/contents/{id}/original` : telechargement de l?original par son proprietaire.
- `GET /api/contents/{id}/certificate` : manifeste, signature, empreintes de fichiers, tatouage et etat du registre du proprietaire.
- `GET /api/registry/integrity` : controle complet du registre, administrateur uniquement.
- `POST /api/contents/search-similar` : multipart `file`, JWT requis; retourne jusqu?a cinq candidats de la bibliotheque du compte.
- `POST /api/verify` : verifie un fichier sans l?enregistrer; retourne verdict, preuves, comparaison, alertes et carte de differences.
- `GET /api/verifications` et `GET /api/verifications/{id}` : historique appartenant au compte.
- `GET /api/verifications/{id}/report` : export PDF reserve au proprietaire du rapport.
- `POST /api/verifications/{id}/report/export` : export temporaire avec l?image soumise si elle est encore disponible dans le navigateur; elle est validee en memoire et non conservee.
- `GET /api/dashboard/stats` : statistiques personnelles; `GET /api/admin/overview` : vue administrateur.
- `GET /api/contents/{id}/protected` : telechargement de la version tatouee, reserve au proprietaire.

Les mots de passe sont hachés avec Argon2. Le premier compte dont le courriel correspond à `ADMIN_EMAIL` reçoit le rôle administrateur; les inscriptions ordinaires reçoivent le rôle utilisateur. Configurez `ADMIN_EMAIL` avant le premier démarrage. Le secret JWT n'a pas de valeur de repli en production : l'API refuse de démarrer s'il est absent ou trop court.

## Modèle de données

Les tables `users`, `contents`, `fingerprints`, `embeddings` (vecteur 2048), `manifests`, `registry_entries` et `verifications` sont creees par Alembic. L?extension pgvector est activee par la migration. Les originaux sont conserves dans le volume local prive.

## Phase 3 : embeddings et recherche de candidats

ResNet50 torchvision pre-entraine est charge en mode evaluation une fois par processus au demarrage. La couche de classification est retiree; un vecteur 2048D L2-normalise est extrait sans reentrainement. L?inference utilise CUDA si disponible et `MODEL_DEVICE=auto`, sinon CPU. Les poids sont telecharges au premier demarrage puis conserves dans le volume Docker `model_cache` (`TORCH_HOME=/models`). Une connexion reseau initiale est requise pour telecharger les poids ImageNet.

Chaque nouvel original est indexe avec son embedding pgvector, son pHash et son dHash. La recherche recupere le pool vectoriel le plus proche et les candidats dont les empreintes perceptuelles passent les distances de Hamming configurees, puis rerank les candidats. Le endpoint public est volontairement limite a la bibliotheque du compte; le moteur de recherche interne accepte un scope global pour le workflow de verification.

Parametres: `MODEL_DEVICE` (`auto`, `cpu`, `cuda`), `EMBEDDING_SIMILARITY_THRESHOLD` (0.82 par defaut), `PHASH_HAMMING_THRESHOLD` (16), `DHASH_HAMMING_THRESHOLD` (16) et `EMBEDDING_CANDIDATE_POOL` (100). Le score combine cosine (70 %) et les deux similarites perceptuelles (15 % chacune). Ce score n?est pas une preuve de copie; `thresholds_calibrated` reste `false` jusqu?a une evaluation representative. Les seuils par defaut sont provisoires.

Pour indexer les images ajoutees avant la phase 3 : depuis `backend`, lancer `python -m scripts.backfill_embeddings`. Les images manquantes ou illisibles sont ignorees avec un message.

## Phase 4 : protection et tracabilite

Chaque nouvel enregistrement conserve les octets originaux et cree un fichier protege separe. Un tatouage DCT classique insere un identifiant hexadecimal de 16 caracteres et un checksum dans les coefficients de frequences moyennes. Les positions sont derivees d?une cle de tatouage dediee. L?identifiant est extrait du fichier protege au certificat. Les signatures cryptographiques, et non le tatouage seul, valident le manifeste.

Le manifeste est un JSON canonique UTF-8 (cles triees, separateurs compacts), signe Ed25519. Le certificat publie le manifeste, la signature et la cle publique brute en base64. Le registre calcule un hash pour chaque entree, lie a l?entree precedente; une exclusion mutuelle PostgreSQL serialise les ajouts concurrents. `/api/registry/integrity` est reserve a l?administration.

Au premier demarrage, deux cles distinctes sont creees dans `KEY_STORAGE_ROOT`: `signing-ed25519.pem` et `watermark-dct.key`. Docker les garde dans le volume persistant `key_storage`, separe du code et des images. Sauvegardez ce volume avec soin; perdre la cle de tatouage empeche d?extraire les marques anciennes et perdre la cle privee rompt la continuite de signature. Ne remplacez pas ces fichiers en production.

Les contenus preexistants peuvent recevoir leurs preuves avec `python -m scripts.backfill_protection` depuis `backend` (apres `python -m scripts.backfill_embeddings` si necessaire). Le tatouage DCT reste sensible aux recadrages, redimensionnements importants et traitements destructifs; il ne constitue ni une preuve de propriete ni une protection cryptographique du contenu.

## Phase 5 : verification et rapports

`POST /api/verify` suit cet ordre : SHA-256 original/protege, extraction du tatouage, candidats pHash/dHash et top-5 embedding, validation des signatures et de la chaine du registre, puis alignement ORB/OpenCV et score SSIM. Un meme fichier ne recoit `AUTHENTIC` que si les preuves sont valides. `TRANSFORMED_COPY` indique une copie probable soutenue par empreintes/tatouage et coherence visuelle; `UNKNOWN` signifie qu?aucune correspondance fiable n?a ete etablie. Une erreur de service retourne HTTP 503 et reste distincte de `UNKNOWN`.

Le fichier soumis est traite en memoire et jamais ajoute au stockage MediaTrust. L?historique conserve les hashes, verdict, scores, preuves et metadonnees du candidat. Seule la carte de differences derivee est conservee pour le rapport. Le PDF inclut l?original seulement si le candidat appartient au compte du demandeur; l?image soumise n?est pas disponible dans un rapport ulterieur. Pour inclure l?image soumise dans le PDF durant la session courante, l?export la transmet une seconde fois et la traite en memoire; aucun fichier soumis n?est garde.

Seuils configurables : cosinus (`EMBEDDING_SIMILARITY_THRESHOLD`), Hamming pHash/dHash (`PHASH_HAMMING_THRESHOLD`, `DHASH_HAMMING_THRESHOLD`) et SSIM (`SSIM_TRANSFORMED_THRESHOLD`). Ils sont provisoires; aucune valeur n?est consideree fiable avant une validation sur un corpus representatif.

Pour generer un jeu d?evaluation a partir de vrais originaux : `cd backend; python -m scripts.generate_variants chemin/vers/originaux chemin/vers/variantes`. Le script cree compression JPEG, redimensionnement, recadrage, luminosite et un manifeste JSONL qui identifie la transformation. Il n?ajoute rien a MediaTrust.

## Limites de cette phase

Les cinq phases fonctionnelles sont implementees. Les seuils doivent encore etre evalues sur des images reelles. Le tatouage peut echouer apres recadrage ou transformation destructrice et ne prouve pas la propriete intellectuelle.

## Vérification de phase

La suite `backend/tests` contient tests de securite, empreintes, doublons, DCT, signatures, registre, SSIM, transformations et API de verification (exact, inconnu et copie probable). `python -m compileall -q app alembic tests scripts` passe. Pytest et le build frontend restent a executer dans un environnement avec dependances installees; l?acces aux registres est indisponible dans l?environnement de developpement courant.
