<div align="center">

# Memory Hub

**Console Web auto-hébergée et passerelle MCP par projet pour Basic Memory**

[简体中文](README.md) | [English](README.en.md) | Français

[![Release](https://img.shields.io/badge/release-v1.1.3-087968.svg)](https://github.com/OCC-Top/memory-hub/releases)
[![License](https://img.shields.io/badge/license-MITNC--1.1-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.13+-3776AB.svg)](https://www.python.org/)
[![Node](https://img.shields.io/badge/node-22+-339933.svg)](https://nodejs.org/)
[![Basic Memory](https://img.shields.io/badge/Basic%20Memory-1.1.0-087968.svg)](https://github.com/basicmachines-co/basic-memory)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17%20%2B%20pgvector-336791.svg)](https://github.com/pgvector/pgvector)

</div>

---

## Présentation

Memory Hub est une console Web légère et auto-hébergée accompagnée d'une passerelle MCP indépendante pour **Basic Memory 1.1.0** avec **PostgreSQL + pgvector**. Elle répond à trois objectifs essentiels : **visualiser votre base de connaissances, modifier les notes en toute sécurité et accorder ou révoquer finement l'accès de chaque agent IA**.

Le système conserve une source de vérité unique pour vos fichiers Markdown et vos vecteurs, ne requiert aucun LLM externe, ne remplace pas vos points d'accès MCP existants et est conçu pour un déploiement sur réseau privé de confiance.

## Fonctionnalités clés

- **Vue d'ensemble** : suivi en temps réel des projets, du nombre de notes, des fragments vectoriels, des dimensions, des versions PostgreSQL / pgvector, de la taille de la base et de l'état des sauvegardes en lecture seule.
- **Bibliothèque & édition sécurisée** : navigation Markdown par projet avec aperçu filtré (`markdown-it` + `DOMPurify`, HTML/scripts désactivés), recherche plein texte, hybride et sémantique, et protection par somme de contrôle contre les écrasements concurrents.
- **Autorisation MCP par projet (V1.1)** : émission de jetons Bearer individuels (1 à 365 jours, secret affiché une seule fois) liés aux identifiants stables de projet (`project.external_id`). Contrôle strict des paramètres d'outils, des tentatives de traversée inter-projets, des recherches globales/par lot (`bm_search`) et des destinations de déplacement (`bm_move`), avec filtrage de `bm_project_list`. Les jetons V1.0 existants migrent en douceur en mode compatible avec un indicateur de migration dans l'interface.
- **Journaux d'audit & statistiques par agent (V1.1)** : enregistrement de l'horodatage, de l'identifiant interne du jeton, de l'outil, du projet, du résultat (`ok` / `denied` / `upstream_error`) et de la latence, sans jamais stocker les corps de requête, les en-têtes d'authentification, les identifiants ni le contenu des notes. Filtrage, export JSON/CSV anonymisé et purge configurable selon la durée de rétention.
- **Graphe de connaissances interactif (V1.1)** : rendu Cytoscape.js chargé à la demande, limite stricte de nœuds, expansion à un saut (1-hop), distinction visuelle des liens bidirectionnels, notes isolées et liens brisés, avec ouverture directe de la note au clic.
- **Sauvegarde & restauration anti-résurrection (V1.1)** : utilitaire CLI autonome et restreint (`scripts/backup_hub.py`) assurant la sauvegarde SQLite en ligne, la vérification SHA-256 et la génération d'un manifeste en lecture seule. La restauration fusionne automatiquement les révocations existantes afin qu'un ancien instantané ne réactive jamais un jeton révoqué.

## Architecture et limites de sécurité

```text
Navigateur (HTTPS + Cookie de session) ──┐
                                         ▼
Agents IA (HTTPS + Jeton Bearer) ───────► Memory Hub (FastAPI + Vue 3 + SQLite)
                                            ├── Écriture & recherche MCP ──► Basic Memory 1.1.0 (Streamable HTTP)
                                            └── Métriques lecture seule  ──► PostgreSQL 17 + pgvector (bm_reader)
```

| Composant | Responsabilité | Frontière de sécurité et de données |
| --- | --- | --- |
| **Interface** (Vue 3, Lucide, Cytoscape.js, markdown-it, DOMPurify) | Vue d'ensemble, notes, graphe, projets, jetons et audit | Session administrateur unique via cookie `Secure; HttpOnly; SameSite=Strict` (validité 8 h, effacée au redémarrage) |
| **Passerelle Backend** (FastAPI, FastMCP, HTTPX) | Authentification, proxy MCP par projet, audit, état de sauvegarde | Ne relaie que les outils et méthodes de contrôle autorisés ; ne transmet jamais les identifiants clients en amont |
| **Pool PostgreSQL lecture seule** (asyncpg) | Listes de notes, métriques et relations du graphe | Impose `default_transaction_read_only=on` et la vérification TLS par certificat feuille épinglé |
| **Stockage d'état local** (SQLite) | Empreintes de jetons, périmètres de projet, journaux d'audit et sessions | Volume dédié ; conteneur exécuté sous l'UID `1000` avec système de fichiers racine en lecture seule et sans privilèges hôte |

## Choix du modèle multilingue (selon le matériel)

Le modèle d’embedding est choisi **lors de l’installation** via `./install.sh` en fonction de la RAM disponible. Pour en changer ultérieurement, exécutez `scripts/switch_model.py` sur l’hôte puis réindexez Basic Memory.

| Modèle | Dim. | RAM rec. | Disque | `semantic_min_similarity` rec. | Usage |
| --- | --- | --- | --- | --- | --- |
| `MiniLM-L12-v2` (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`) | 384 | 0,5–1 Go | ~470 Mo | `0.38` | Machines modestes / NAS léger |
| `paraphrase-multilingual-mpnet-base-v2` | 768 | 1,2–2 Go | ~1,1 Go | `0.42` | 4 Go+ de RAM, bon équilibre |
| `intfloat/multilingual-e5-large` | 1024 | 2,5–4 Go | ~2,2 Go | `0.72` | 8 Go+ de RAM, meilleur alignement ZH/EN/FR |

> Le seuil `semantic_min_similarity` reste ajustable à chaud dans la barre de recherche, avec un bouton **Afficher les notes sous le seuil** si aucun résultat ne correspond.

## Démarrage rapide (Installateur officiel)

Téléchargez l’archive précompilée et son fichier de contrôle depuis [Releases](https://github.com/OCC-Top/memory-hub/releases/latest) :

```bash
curl -fsSLO https://github.com/OCC-Top/memory-hub/releases/download/v1.1.3/memory-hub-v1.1.3.tar.gz
curl -fsSLO https://github.com/OCC-Top/memory-hub/releases/download/v1.1.3/SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt --ignore-missing

tar -xzf memory-hub-v1.1.3.tar.gz
cd memory-hub-v1.1.3
chmod +x install.sh
./install.sh
```

`install.sh` détecte la mémoire disponible, guide le choix du modèle, génère `compose.yaml` et `.env`, et initialise le mot de passe administrateur en hachage `scrypt` salé (jamais en clair sur disque).

### 1. Prérequis

- Un service **Basic Memory 1.1.0** (Streamable HTTP) accessible ainsi que **PostgreSQL 17 + pgvector**.
- Un rôle PostgreSQL en lecture seule `bm_reader` (base d'exemple : `basic_memory`) :

```sql
GRANT USAGE ON SCHEMA public TO bm_reader;
GRANT SELECT ON TABLE public.project, public.entity, public.relation, public.search_vector_embeddings TO bm_reader;
```

> Si le droit sur `relation` n'est pas encore accordé, toutes les fonctionnalités hors graphe de connaissances restent opérationnelles.

### 2. Préparer la configuration et les secrets

```bash
cp compose.example.yaml compose.yaml
mkdir -p data secrets
```

Limitez l'accès à `data/` et `secrets/` à l'UID `1000` du conteneur et à l'administrateur de l'hôte. Placez les fichiers suivants dans `secrets/` (**ne les versionnez jamais dans Git**) :

| Fichier | Rôle |
| --- | --- |
| `admin` | *(Facultatif, premier démarrage uniquement)* Mot de passe initial à forte entropie (20 caractères min.) ; converti automatiquement en hachage `scrypt` salé dans `hub.db` au premier lancement afin de pouvoir supprimer le fichier en clair, ou initialisé directement via `scripts/reset_password.py` |
| `reader` | Mot de passe du rôle PostgreSQL en lecture seule `bm_reader` |
| `pg.crt` | Certificat feuille PEM du serveur PostgreSQL pour la vérification TLS épinglée |
| `server.crt`, `server.key` | Chaîne de certificats HTTPS et clé privée de Memory Hub |

### 3. Configurer l'environnement et démarrer

Définissez les variables requises dans votre `compose.yaml` ou `.env` local :

- `BM_NETWORK` : réseau Docker externe partagé avec Basic Memory
- `PUBLIC_HOSTS` : hôtes HTTPS autorisés en minuscules `hôte:port` (séparés par des virgules)
- `ALLOW_NETS` : plages CIDR sources autorisées telles que vues par le conteneur (séparées par des virgules)
- `MCP_URL` / `PGHOST` : adresses internes de Basic Memory et PostgreSQL
- `BACKUP_STATUS_FILE` *(optionnel)* : chemin du manifeste d'état de sauvegarde en lecture seule (par défaut `/state/backup-status.json`)

Lancez le service :

```bash
docker compose up -d --build
```

Ouvrez l'adresse HTTPS pour vous connecter, vérifier l'état global, la lecture par chemin exact et le graphe, puis créez les jetons de vos agents.

## Accès MCP des agents et isolation par projet

Chaque agent doit utiliser un jeton Bearer dédié émis depuis la page **Jetons d'accès** :

- **Point d'accès** : `https://<host>:8444/mcp`
- **Transport** : Streamable HTTP (JSON ou SSE tamponné par requête ; pas de flux GET permanent indépendant)
- **Authentification** : `Authorization: Bearer <token>` (injecté via un gestionnaire de secrets ou une variable d'environnement contrôlée)

Règles d'accès :

- **Moindre privilège par défaut** : les nouveaux jetons sont limités à des projets sélectionnés et en lecture seule (1 à 365 jours) ; n'accordez l'écriture/suppression qu'en cas de besoin explicite.
- **Isolation stricte** : vérification de `project`, `projects`, `all_projects`, `destination_project` et blocage des chemins `<project>/path`, `memory://` et `..`. La création ou suppression de projets via le proxy est interdite.
- **Migration V1.0** : les jetons V1.0 existants conservent le mode compatible tous projets avec un avertissement dans l'interface afin d'assurer une transition sans interruption.

## Sauvegarde et restauration

Le conteneur Web ne dispose d'aucun droit d'administration sur l'hôte. Exécutez l'outil autonome `scripts/backup_hub.py` depuis une tâche planifiée ou un script d'exploitation restreint :

```bash
# 1. Créer une sauvegarde vérifiée et mettre à jour le manifeste en lecture seule
python3 scripts/backup_hub.py backup \
  --state-db ./data/hub.db \
  --notes-dir /path/to/notes \
  --out-dir /path/to/backup-bundle \
  --status-file ./data/backup-status.json

# 2. Vérifier les empreintes SHA-256 et l'intégrité SQLite
python3 scripts/backup_hub.py verify --bundle /path/to/backup-bundle

# 3. Restaurer l'état et les notes tout en préservant les révocations existantes
python3 scripts/backup_hub.py restore \
  --bundle /path/to/backup-bundle \
  --state-db ./data/hub.db \
  --notes-dir /path/to/notes \
  --preserve-revocations-from /path/to/current-hub.db
```

## Développement et tests

Requiert **Node 22+** et **Python 3.13+**.

```bash
# Installer les dépendances et compiler l'interface dans dist/
npm ci && npm run build
pip install -r requirements.txt pytest

# Lancer les tests unitaires et API (isolation, audit anonymisé, graphe et restauration sécurisée)
PYTHONPATH=. pytest -v
```

### Tests d'intégration (environnement jetable uniquement)

`tests/integration.py` effectue des écritures et suppressions réelles : **ne le lancez jamais sur la production**. Utilisez une pile de test entièrement isolée :

```bash
DISPOSABLE_TEST=YES \
TEST_URL=https://127.0.0.1:8444 \
TEST_CA=/path/to/test-ca.crt \
TEST_PASSWORD_FILE=/path/to/test-admin-password \
python3 tests/integration.py
```

## Feuille de route

Consultez [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) pour le détail des jalons et des critères de validation :

- **V1.0** *(Publiée)* : console Web, édition/aperçu Markdown sécurisé, recherche plein texte/hybride/vectorielle, jetons individuels et révocation.
- **V1.1** *(Publiée)* : autorisation par projet, journaux d'audit anonymisés et statistiques, graphe Cytoscape.js, état de sauvegarde en lecture seule et restauration anti-résurrection.
- **V2.0** *(Prévue)* : historique de versions avec restauration sûre, détection de doublons assistée par vecteurs, revue des notes orphelines ou obsolètes.

## Licence

Ce projet est distribué sous licence **MIT + No Capture License (MITNC-1.1)** (`SPDX-License-Identifier: LicenseRef-MITNC-1.1`), une licence source-available (non OSI Open Source). Elle accorde gratuitement le droit d'utiliser, copier, modifier, distribuer et commercialiser l'œuvre à toute partie non exclue, tout en réservant les droits de fouille de textes et de données (TDM) à l'encontre des parties exclues. Voir [LICENSE](LICENSE) pour le texte intégral.
