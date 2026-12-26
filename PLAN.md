# MediaTrust — plan de réalisation

## Architecture proposée

Application monolithique modulaire : une SPA React/Vite/TypeScript communique avec une API FastAPI. PostgreSQL avec pgvector porte les données relationnelles et les empreintes vectorielles. SQLAlchemy et Alembic gèrent le schéma. Les fichiers restent dans un volume local privé du backend. Un service applicatif dédié à l'authentification émet des JWT; les routes appliquent des dépendances de rôle et de propriété. Le modèle de vision sera chargé dans un service partagé au démarrage de l'API. Docker Compose orchestre le frontend, l'API et PostgreSQL.

```mermaid
flowchart LR
  U[Utilisateur] --> W[React + Vite]
  W -->|REST / JWT| A[FastAPI]
  A --> S[Services métier]
  S --> D[(PostgreSQL + pgvector)]
  S --> F[(Stockage local privé)]
  S --> M[ResNet50 / OpenCV]
  A -->|Alembic| D
```

## Phases

### Phase 1 — Architecture et authentification
- [x] Analyser le répertoire de travail
- [x] Définir l'architecture modulaire
- [x] Créer la structure frontend/backend
- [x] Configurer PostgreSQL + pgvector et Docker Compose
- [x] Définir les modèles users, contents, fingerprints, embeddings, manifests, registry_entries, verifications
- [x] Configurer Alembic
- [x] Implémenter inscription, connexion, `/me`, JWT et rôles utilisateur/administrateur
- [x] Ajouter `.env.example`, documentation d'installation et diagramme
- [x] Vérifier la phase et documenter les résultats (syntaxe Python réussie; intégration bloquée par les dépendances réseau manquantes)

### Phase 2 — Enregistrement des images
- [x] Validation JPG/JPEG/PNG et téléversement sécurisé
- [x] SHA-256, pHash, dHash et détection des doublons exacts
- [x] Enregistrement des métadonnées, stockage original et consultation autorisée
- [x] Interface d?enregistrement, apercu et liste des contenus
- [x] Tests automatises de validation image et API de doublon
- [x] Exécuter les tests et compiler le frontend dans Docker

### Phase 3 — Recherche par similarité
- [x] Charger ResNet50 pré-entraîné une fois, extraction normalisée 2048D
- [x] Persister et rechercher embeddings avec pgvector (top 5)
- [x] Combiner distances de Hamming et similarité cosinus avec seuils configurables
- [x] Documenter les seuils configurables et leur caractère provisoire

### Phase 4 — Protection et traçabilité
- [x] Tatouage DCT, insertion/extraction avec clé dédiée
- [x] Manifeste canonique signé Ed25519 et vérification
- [x] Registre chaîné et contrôle d'intégrité
- [x] Séparer original/protégé et clés de signature/tatouage
- [x] Certificat avec validation de signature, fichiers, tatouage et registre
- [x] Acces administrateur au controle d?integrite du registre
- [x] Scripts de rattrapage pour les contenus precedents

### Phase 5 — Vérification
- [x] Workflow exact, tatouage, empreintes, embedding et verdicts
- [x] Contrôle des preuves, signatures et registre avec alertes
- [x] Alignement OpenCV/SSIM et carte des différences
- [x] Rapport consultable et export PDF
- [x] Historique, dashboard, administration et interfaces complètes
- [x] Tests des transformations, preuves invalides et cas limites
- [x] Script de génération de variantes, README final et vérification globale
- [x] Exécuter Pytest dans Docker, 28 tests réussis lors du dernier essai communiqué
- [x] Confirmer le build frontend dans Docker avec `npm run build`

## État

Les phases 1 à 5 sont implémentées. Le démarrage Docker, la santé de l'API et
les parcours dans l'interface ont été confirmés. Le dernier résultat Pytest
communiqué indique 28 tests réussis et un avertissement Starlette.
Le build frontend a réussi dans Docker. Les seuils de similarité restent
provisoires.
