# outsearch

**Moteur de recherche et d'intelligence web open source pour agents IA, exposé via MCP.**

outsearch combine recherche web, extraction profonde, crawl, classement hybride, recherche sémantique, vérification de sources et recherche récursive — sans clé API obligatoire, sans abonnement, entièrement auto-hébergeable.

Ce n'est pas un wrapper autour de Tavily, Exa ou Firecrawl : le cœur (routage, récupération parallèle, classement, extraction, vérification, optimisation de contexte) est implémenté dans ce dépôt. Les services commerciaux ne sont que des adaptateurs optionnels pour le benchmark ou un fallback explicite.

---

## Sommaire

- [Fonctionnalités](#fonctionnalités)
- [Démarrage rapide](#démarrage-rapide)
- [Connexion à Claude Code](#connexion-à-claude-code)
- [Outils MCP](#outils-mcp)
- [Configuration](#configuration)
- [Docker](#docker)
- [Démonstration](#démonstration)
- [Benchmarks](#benchmarks)
- [Sécurité](#sécurité)
- [Limites](#limites)
- [Structure du projet](#structure-du-projet)

---

## Fonctionnalités

- **Query Intelligence** : classification d'intention (factuelle, actualité, scientifique, technique, documentaire, entreprise, produit, sémantique, approfondie, privée, navigationnelle), fraîcheur, complexité.
- **Routage adaptatif** : sélection dynamique des sources selon l'intention, la latence, la fiabilité observée et le coût. Aucune source interrogée systématiquement.
- **Récupération parallèle asynchrone** : multi-requêtes, retries avec backoff, timeouts, rate limiting, cache TTL, annulation, retour anticipé dès que des résultats pertinents existent.
- **Fournisseurs gratuits sans clé** : DuckDuckGo, Ecosia, Wikipédia, GitHub, arXiv, StackExchange, Hacker News, SearXNG (optionnel).
- **Classement hybride** : BM25 + similarité vectorielle + RRF + fraîcheur + qualité de source + diversité de domaines + déduplication exacte et quasi-dupliquée.
- **Extraction profonde** : HTML, pages JavaScript (Playwright optionnel), PDF, JSON, Markdown, texte ; fallback automatique Trafilatura → readability → HTML.
- **Filtrage publicitaire (`block_ads`, activé par défaut)** : listes EasyList/EasyPrivacy + interception réseau Playwright (`page.route`), nettoyage HTML des nœuds publicitaires, fallback automatique sans bloqueur si un site refuse de s'afficher, abandon propre si l'accès reste refusé.
- **Crawler** : sitemap, liens, priorisation, profondeur/pages, robots.txt, délais, déduplication, reprise après interruption.
- **Recherche sémantique** : index local, chunks, BM25 + vecteurs, filtrage de métadonnées.
- **Recherche récursive** : décomposition, vagues parallèles, détection de lacunes, relances ciblées, synthèse sourcée extractive.
- **Vérification** : provenance complète, clusters de sources indépendantes, corroboration, contradictions heuristiques.
- **Optimiseur de contexte LLM** : Markdown/JSON compact, budget de tokens, pagination, citations, avertissement contenu non fiable.
- **Données privées** : index isolé pour documents et dépôts Git, jamais mélangé au web public.
- **MCP** : 19 outils, transport stdio et streamable HTTP, schémas stricts, erreurs typées, tâches longues annulables.

---

## Démarrage rapide

Prérequis : Python 3.11+ (testé sur 3.14), pip.

```bash
git clone https://github.com/anonyme-afk/outsearch.git
cd outsearch

python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

pip install -e ".[server]"
```

Vérifier :

```bash
python -m pytest -q
outsearch --help
```

Lancer le serveur en stdio (mode MCP) :

```bash
outsearch --transport stdio
```

Lancer le serveur en HTTP streamable :

```bash
export OUTSEARCH_BEARER_TOKEN="change-me"     # PowerShell : $env:OUTSEARCH_BEARER_TOKEN="change-me"
outsearch --transport streamable-http --host 127.0.0.1 --port 8765
```

> Aucune clé API n'est nécessaire. DuckDuckGo, Ecosia, Wikipédia, GitHub, arXiv, StackExchange et Hacker News fonctionnent sans clé.

---

## Connexion à Claude Code

### Option A — stdio (recommandé en local)

```bash
claude mcp add outsearch -- python -m outsearch.mcp.server --transport stdio
```

Ou dans `~/.claude.json` / `.mcp.json` :

```json
{
  "mcpServers": {
    "outsearch": {
      "command": "python",
      "args": ["-m", "outsearch.mcp.server", "--transport", "stdio"],
      "env": {
        "OUTSEARCH_PRIVATE_ROOTS": "/chemin/vers/mes/documents"
      }
    }
  }
}
```

### Option B — HTTP streamable (serveur distant)

```bash
outsearch --transport streamable-http --host 0.0.0.0 --port 8765
```

Configuration client :

```json
{
  "mcpServers": {
    "outsearch": {
      "type": "http",
      "url": "http://localhost:8765/mcp",
      "headers": {
        "Authorization": "Bearer change-me"
      }
    }
  }
}
```

Vérifier la santé : `curl http://localhost:8765/health`.

### Vérification de la connexion

Dans Claude Code :

```
> Utilise outsearch pour chercher les dernières informations sur le Model Context Protocol
```

Le client doit découvrir 19 outils et renvoyer des résultats sourcés.

---

## Outils MCP

### Recherche

| Outil | Description |
|---|---|
| `web_search` | Recherche web classée, dédupliquée, avec provenance. Markdown ou JSON. |
| `deep_search` | Recherche élargie multi-facettes avec enrichissement du contenu. |
| `semantic_search` | Recherche sémantique web ou privée. |
| `news_search` | Actualités avec fraîcheur configurable. |
| `research` | Recherche récursive avec synthèse sourcée extractives. |

### Extraction

| Outil | Description |
|---|---|
| `web_extract` | Extraction d'une URL en Markdown + métadonnées (`block_ads=true` par défaut). |
| `batch_extract` | Extraction parallèle de plusieurs URLs (`block_ads=true` par défaut). |
| `web_scrape` | Scraping d'une page en Markdown propre (`block_ads=true` par défaut). |

### Crawling

| Outil | Description |
|---|---|
| `web_crawl` | Crawl borné avec reprise, jobs d'arrière-plan et `block_ads=true` par défaut. |
| `web_map` | Découverte d'URLs (sitemaps + liens). |
| `crawl_status` | Statut et résultat d'un job. |
| `cancel_job` | Annulation d'un job long. |

### Intelligence

| Outil | Description |
|---|---|
| `answer_search` | Réponse extractive avec citations. |
| `verify_sources` | Provenance, sources indépendantes, contradictions. |
| `compare_sources` | Comparaison de sources côte à côte. |
| `search_similar` | Contenus similaires à une requête ou une URL. |

### Données privées

| Outil | Description |
|---|---|
| `index_documents` | Indexation de documents locaux autorisés. |
| `index_repository` | Indexation d'un dépôt Git local ou public. |
| `private_search` | Recherche dans l'index privé uniquement. |

---

## Configuration

Tout est optionnel. Voir `.env.example` et `config/outsearch.yaml`.

Variables principales :

| Variable | Défaut | Rôle |
|---|---|---|
| `OUTSEARCH_SEARX_URL` | — | Instance SearXNG (JSON activé) |
| `OUTSEARCH_BEARER_TOKEN` | — | Jeton requis pour HTTP distant (MCP et API REST) |
| `OUTSEARCH_PRIVATE_ROOTS` | — | Racines autorisées pour les données privées |
| `OUTSEARCH_ALLOW_PRIVATE_NETWORKS` | `false` | Autoriser les réseaux privés (déconseillé) |
| `OUTSEARCH_RENDER_JS` | `false` | Rendu JavaScript par défaut |
| `TAVILY_API_KEY`, `EXA_API_KEY`, `FIRECRAWL_API_KEY` | — | Adaptateurs commerciaux optionnels |

---

## Docker

```bash
cp .env.example .env
docker compose up -d --build
curl http://127.0.0.1:8765/health
```

Le `docker-compose.yml` inclut SearXNG (optionnel) et le serveur outsearch. Définir impérativement `OUTSEARCH_BEARER_TOKEN` avant toute exposition réseau.

---

## Démonstration

```bash
python scripts/demo.py
```

La démonstration exécute, sur des sources gratuites réelles :

1. Une question complexe.
2. L'analyse d'intention.
3. Le choix des sources.
4. Plusieurs recherches parallèles.
5. L'extraction de pages.
6. La déduplication.
7. Le classement.
8. La vérification des sources.
9. Un résultat optimisé pour LLM.

Scénarios supplémentaires : `python scripts/demo.py --scenario technical`, `--scenario news`, `--scenario research`, `--scenario extract`, `--scenario crawl`.

---

## Benchmarks

```bash
python -m outsearch.benchmarks.run --limit 10
python -m outsearch.benchmarks.run --limit 10 --compare-commercial
```

Les résultats bruts sont conservés dans `outsearch/benchmarks/results/`. Les comparaisons commerciales ne sont exécutées que si les clés existent ; sinon elles sont marquées `skipped`, jamais inventées.

Voir `BENCHMARKS.md` pour les dernières mesures.

---

## Sécurité

Voir `SECURITY.md` et `AUDIT.md`. Points clés :

- Protection SSRF complète (validation, DNS filtrant, redirections).
- Contenu web traité comme non fiable ; détection d'injection de prompt.
- Limites de taille, timeouts, concurrence bornée.
- Index privé isolé.
- Authentification bearer pour le transport HTTP.

---

## Limites

- Les moteurs HTML gratuits peuvent limiter le débit ou renvoyer des challenges.
- Bing HTML est désactivé par défaut (résultats hors-sujet observés).
- Pas de LTR ni de cross-encoder embarqué en v1.
- Pas de crawl distribué.
- La synthèse de `research` est extractive, jamais générative.
- L'index privé est local et mono-processus.

---

## Structure du projet

```
outsearch/
  outsearch/
    intelligence/     # intention, routage, recherche récursive
    retrieval/        # moteur parallèle, façade de recherche
    providers/        # fournisseurs gratuits et adaptateurs optionnels
    ranking/          # BM25, dense, RRF, qualité, diversité, dédup
    extraction/       # HTML, PDF, JS, Markdown
    crawler/          # sitemap, robots, reprise
    indexing/         # index sémantique local
    verification/     # provenance, corroboration, contradictions
    optimization/     # contexte LLM
    private_data/     # données privées isolées
    mcp/              # serveur MCP
    api/              # API REST minimale
    benchmarks/       # jeu de requêtes, métriques, harnais
  tests/
  docs/
  scripts/
  docker/
  config/
```

---

## État de livraison (v0.1.0)

- 69 tests pytest verts (dont 8 tests de non-régression issus de l'audit, voir `AUDIT.md`).
- MCP stdio et HTTP streamable validés avec le client MCP officiel (protocole 2025-11-25).
- Benchmark réel : 29 requêtes, Precision@10 0,907, nDCG@10 0,912, MRR 0,983 (voir `BENCHMARKS.md`).
- Docker Compose fourni mais non exécuté dans l'environnement de build (Docker absent).
- Détail complet des critères et limites : `docs/DELIVERY_CHECKLIST.md`.

## Licence

Apache 2.0. Voir `LICENSE`.
