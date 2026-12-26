# MediaTrust — État du projet

## Référence et portée

La phase 5 est déclarée validée par le responsable du projet. Le PDF
`Projet10_protected_unlocked.pdf` décrit le projet de traçabilité des contenus
multimédias. Ses exigences servent de référence aux écarts ci-dessous.
Les phases 6 à 10 sont réservées aux collègues et ne sont pas implémentées.
Ce document décrit le dépôt actuel, sans modifier son comportement.

## Comment lire les statuts

- **Testée** signifie qu’un test automatisé correspondant existe et faisait partie
  de la suite dont le dernier résultat communiqué était 28 réussites et un
  avertissement Starlette. Ce résultat provient de l’essai de l’utilisateur.
- **Partielle** signifie que le code existe mais que seule une partie du parcours
  est couverte, ou que la vérification repose sur un essai manuel rapporté.
- **Non testée** signifie qu’aucun résultat spécifique n’est établi ici.

Le build TypeScript/Vite a réussi dans Docker et `/api/health` a répondu
`{"status":"ok"}` lors des vérifications précédentes. Ces constats ne constituent
pas un audit exhaustif ni une mesure de performance.

## Phase 1 — Architecture et authentification

| Fonctionnalité | Fichiers principaux | Statut | Vérification |
|---|---|---|---|
| Interface React et API FastAPI | `frontend/src/App.tsx`, `backend/app/main.py` | Partielle | Build frontend et ouverture de l’interface rapportés |
| PostgreSQL, pgvector, migrations | `docker-compose.yml`, `backend/alembic/`, `backend/app/models/` | Partielle | Démarrage Docker et migrations observés lors des essais |
| Comptes, connexion, rôles, session | `backend/app/api/auth.py`, `backend/app/api/deps.py`, `backend/app/core/security.py` | Partielle | Tests de fonctions présents dans `test_security.py`, parcours manuel rapporté |
| Santé HTTP | `backend/app/main.py` | Partielle | Réponse HTTP constatée |

La session utilise un JWT et les mots de passe sont hachés. Le rôle
administrateur est attribué à l’inscription selon `ADMIN_EMAIL`. La santé HTTP
confirme que l’API répond, pas que chaque parcours métier fonctionne.

## Phase 2 — Enregistrement et empreintes

| Fonctionnalité | Fichiers principaux | Statut | Vérification |
|---|---|---|---|
| Validation JPEG/PNG, taille et dimensions | `backend/app/services/image_ingest.py` | Testée | `test_image_ingest.py` |
| SHA-256, pHash, dHash | même service | Testée | `test_image_ingest.py` |
| Enregistrement, doublon exact | `backend/app/api/contents.py` | Testée | `test_content_api.py` |
| Liste, détail et aperçu | `backend/app/api/contents.py`, `frontend/src/App.tsx` | Partielle | Parcours manuel rapporté |

Les octets originaux sont stockés dans le volume local de l’API. Un doublon
exact est refusé globalement. La limite par défaut est de 15 728 640 octets et
40 millions de pixels. La date et l’auteur sont déclaratifs.

## Phase 3 — IA et recherche de similarité

| Fonctionnalité | Fichiers principaux | Statut | Vérification |
|---|---|---|---|
| ResNet50 préentraîné, vecteur normalisé de 2 048 valeurs | `backend/app/services/vision.py`, `backend/app/main.py` | Partielle | Chargement au démarrage constaté, pas de benchmark dédié |
| Recherche pgvector et classement combiné | `backend/app/services/vision.py`, `backend/app/api/contents.py` | Partielle | Distance de Hamming testée dans `test_similarity.py`, intégration rapportée |
| Rattrapage des embeddings | `backend/scripts/backfill_embeddings.py` | Non testée | Exécution dédiée non rapportée |

Le classement combine cosinus (70 %), similarité pHash (15 %) et dHash
(15 %). Les seuils sont configurables et provisoires. Aucun rappel supérieur
à 90 % ni taux de faux rapprochements inférieur à 1 % n’est établi.
La recherche des empreintes parcourt les lignes en Python, ce qui limite la
montée en charge. Aucun entraînement spécifique n’est réalisé.

## Phase 4 — Tatouage, signature et registre

| Fonctionnalité | Fichiers principaux | Statut | Vérification |
|---|---|---|---|
| Version avec tatouage DCT | `backend/app/services/watermark.py` | Testée | `test_watermark.py` |
| Manifeste signé et registre chaîné | `backend/app/services/manifests.py` | Testée | `test_manifests.py` |
| Persistance des clés | `backend/app/services/keys.py` | Testée | `test_security_keys.py` |
| Certificat et rattrapage | `backend/app/api/contents.py`, `backend/scripts/backfill_protection.py` | Partielle | Certificat consultable dans le parcours rapporté, rattrapage non confirmé |

L’original et la version protégée sont conservés séparément. Le manifeste
contient une signature Ed25519 et le registre local relie ses entrées par
hachage. Le registre ne fournit pas d’horodatage externe indépendant. Le
tatouage peut devenir illisible après transformation. Un enregistrement ne
prouve pas à lui seul la propriété intellectuelle.

## Phase 5 — Vérification, interface et rapports

| Fonctionnalité | Fichiers principaux | Statut | Vérification |
|---|---|---|---|
| Recherche exacte et verdicts | `backend/app/services/verification.py`, `backend/app/api/verifications.py` | Testée | `test_verification_api.py` |
| Alignement, SSIM et carte des différences | `backend/app/services/comparison.py` | Testée | `test_comparison.py` |
| Historique et export PDF | `backend/app/api/verifications.py`, `frontend/src/App.tsx` | Partielle | Routes présentes, export sans test dédié identifié |
| Tableau de bord et administration | `backend/app/api/dashboard.py`, `backend/app/api/registry.py`, `frontend/src/App.tsx` | Non testée | Interfaces et routes présentes, validation dédiée non rapportée |

`AUTHENTIC` exige une égalité de fichier et des preuves valides.
`TRANSFORMED_COPY` indique une copie probable selon les signaux disponibles.
`UNKNOWN` signifie qu’aucune correspondance fiable n’est établie. Une erreur
technique est distincte de ces verdicts. Le fichier soumis n’est pas ajouté
automatiquement à la collection. Une carte de différences peut être conservée.

### Vérifier le parcours des phases 1 à 5

1. Démarrer avec Docker selon [GUIDE_CONTINUATION.md](GUIDE_CONTINUATION.md).
2. Créer un compte, enregistrer une image et ouvrir son détail.
3. Soumettre le même fichier, puis une copie redimensionnée et une image sans
   rapport. Examiner les verdicts et leurs explications.
4. Ouvrir l’historique et essayer l’export PDF.
5. Exécuter `docker compose exec api python -m pytest -q`.

## Écarts et limites par rapport au cahier des charges

- Les objectifs PSNR supérieur à 38 dB, BER faible, rappel supérieur à 90 %
  et faux rapprochements inférieurs à 1 % sont indicatifs et non mesurés ici.
- Les objectifs de latence sous 5 s et de recherche sous 1 s sur 100 000
  empreintes ne sont pas établis. Aucun résultat de charge n’est disponible.
- Le stockage de l’original est systématique lors de l’enregistrement. L’option
  de ne pas le conserver n’est pas exposée.
- L’historique des vérifications existe. Un journal d’audit exhaustif et un
  contrôle périodique automatique du registre ne sont pas démontrés.
- La démonstration est locale. TLS, gestion externe des clés, versionnage des
  modèles et pipeline de livraison ne sont pas livrés.
- Les vidéos, MinIO et la supervision avancée sont absents.

## Phase 6 — Évaluation et amélioration de la détection de copies

**État** — plan proposé, aucun code de phase 6 présent dans le dépôt.

**Objectif** — mesurer la recherche visuelle sur des sources indépendantes.

- [ ] Définir le corpus, ses licences et la séparation par image source.
- [ ] Préparer les variantes et les négatifs annotés.
- [ ] Mesurer rappel, précision, faux rapprochements et latence par transformation.
- [ ] Choisir les seuils sur validation puis figer le test.
- [ ] Documenter les limites et décider si une amélioration est nécessaire.

**Dépendances** — services de vision des phases 2 et 3, corpus autorisé,
stockage d’essai distinct. **Acceptation** — protocole reproductible et résultats
réels sur test, avec objectifs du cahier des charges comparés aux mesures.
Tout entraînement éventuel requiert une décision préalable.

## Phase 7 — Tatouage DWT-DCT avec correction d’erreurs

**État** — non implémentée. **Objectif** — étudier une nouvelle version de
tatouage et mesurer sa qualité visuelle et sa récupération.

- [ ] Définir les versions et le format des résultats attendus.
- [ ] Préparer un protocole d’évaluation PSNR, SSIM, BER et extraction.
- [ ] Comparer la nouvelle version à la version DCT existante.
- [ ] Documenter les limites et la compatibilité des contenus existants.

**Dépendances** — phase 4 et protocole de phase 6. **Acceptation** — rapport
comparatif reproductible, résultats mesurés et décision explicite sur la version.

## Phase 8 — MLOps

**État** — non implémentée. **Objectif** — tracer les expériences, données et
versions de modèles avec MLflow et DVC.

- [ ] Définir les conventions de versionnage et les fiches de modèles.
- [ ] Préparer le suivi des expériences et la reproductibilité des données.
- [ ] Définir les critères de qualité et la décision de promotion.
- [ ] Documenter la migration des embeddings lors d’un changement de modèle.

**Dépendances** — corpus et mesures de phase 6, modèles versionnés. **Acceptation**
— une expérience est retrouvable, ses résultats sont associés aux versions et
la promotion est documentée.

## Phase 9 — DevSecOps

**État** — non implémentée. **Objectif** — confier à l’équipe responsable la
préparation et la validation des livrables DevSecOps du cahier des charges.

- [ ] Désigner les responsables et définir le périmètre de revue.
- [ ] Faire établir les livrables de CI/CD, d’analyse, de gestion des clés,
  d’audit et de modélisation des menaces par les personnes habilitées.
- [ ] Consigner les décisions, les écarts et les validations de l’équipe.

**Dépendances** — dépôt et versions de référence, responsabilités définies.
**Acceptation** — livrables examinés et approuvés par les responsables concernés.
Les procédures techniques de sécurité restent à définir par cette équipe.

## Phase 10 — Vidéo, MinIO et supervision

**État** — non implémentée. **Objectif** — étendre les médias pris en charge,
le stockage et la visibilité sur le fonctionnement.

- [ ] Définir formats vidéo, limites de taille et parcours utilisateur.
- [ ] Définir le passage du stockage local à MinIO et les critères de reprise.
- [ ] Définir les indicateurs de disponibilité, latence et capacité.
- [ ] Documenter les essais et le retour à la version précédente.

**Dépendances** — architecture actuelle, contrats API et capacité de stockage.
**Acceptation** — démonstration vidéo, parcours de stockage et indicateurs
documentés et vérifiés dans un environnement dédié.

## Livrables finaux à préparer

- [ ] Démonstration avec fichier identique, variante et image inconnue, puis
  présentation des limites et des rapports.
- [ ] Rapport décrivant architecture, protocole, résultats réellement obtenus,
  écarts et décisions.
- [ ] Présentation de dix minutes avec schéma, démonstration et conclusion.
- [ ] Fiches des modèles et références de version lorsque les phases suivantes
  auront produit ces éléments.
