# ARCHITECTURE.md

## 1. Vue d'ensemble

outsearch est un moteur de recherche et d'intelligence web pour agents IA, exposé via MCP. Il ne s'agit pas d'un wrapper : il possède son propre pipeline d'orchestration, de routage, de récupération, de classement, d'extraction, de vérification et d'optimisation de contexte. Les services commerciaux (Tavily, Exa, Firecrawl) ne sont que des adaptateurs optionnels.

```
Question
   │
   ▼
┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐
│ Query Intelligence│──▶│ Adaptive Router   │──▶│ Parallel Retrieval│
│ (intent, fraîcheur)│   │ (sources, budget) │   │ (async, retry)    │
└──────────────────┘   └──────────────────┘   └──────────────────┘
                                                        │
                           ┌────────────────────────────┴─────────────┐
                           ▼                                          ▼
                 ┌──────────────────┐                       ┌──────────────────┐
                 │ Hybrid Ranking    │                       │ Deep Extraction   │
                 │ BM25+dense+RRF    │                       │ HTML/JS/PDF/MD    │
                 └──────────────────┘                       └──────────────────┘
                           │                                          │
                           └───────────────┬──────────────────────────┘
                                           ▼
                              ┌──────────────────────────┐
                              │ Verification / Research   │
                              │ provenance, contradictions│
                              └──────────────────────────┘
                                           │
                                           ▼
                              ┌──────────────────────────┐
                              │ LLM Context Optimizer     │
                              │ Markdown/JSON, budget     │
                              └──────────────────────────┘
                                           │
                                           ▼
                                     MCP response
```

## 2. Modules

| Module | Rôle |
|---|---|
| `outsearch/intelligence/query_intelligence.py` | Classification d'intention, fraîcheur, expansion de requête |
| `outsearch/intelligence/router.py` | Routage adaptatif (intention, disponibilité, fiabilité EWMA, latence, coût) |
| `outsearch/retrieval/parallel.py` | Fan-out asynchrone multi-requêtes × multi-fournisseurs, timeouts, retry, rate limiting, cache |
| `outsearch/providers/` | Fournisseurs gratuits (DuckDuckGo, Ecosia, Wikipédia, GitHub, arXiv, SearXNG) et adaptateurs commerciaux optionnels |
| `outsearch/ranking/` | BM25, embeddings hash, RRF, fraîcheur, qualité de source, diversité, déduplication |
| `outsearch/extraction/` | Trafilatura → readability → fallback HTML → Playwright ; PDF, JSON, Markdown |
| `outsearch/crawler/` | Sitemap, liens, priorisation, profondeur/pages, robots.txt, reprise |
| `outsearch/indexing/` | Index sémantique local (chunks, BM25 + vecteurs) |
| `outsearch/private_data/` | Index privé isolé (documents, dépôts Git) |
| `outsearch/verification/` | Provenance, clusters de sources indépendantes, corroboration, contradictions |
| `outsearch/optimization/` | Markdown/JSON compact, budget de tokens, pagination, citations |
| `outsearch/mcp/` | Serveur MCP (stdio + streamable HTTP), 19 outils |
| `outsearch/api/` | API REST minimale (santé, recherche, extraction, recherche approfondie) |
| `outsearch/benchmarks/` | Jeu de requêtes, métriques, harnais reproductible |

## 3. Flux d'une recherche

1. **Analyse** : intention (factuelle, actualité, scientifique, technique, documentaire, entreprise, produit, sémantique, approfondie, privée, navigationnelle), fraîcheur, complexité, mots-clés.
2. **Routage** : sélection d'un sous-ensemble de fournisseurs selon l'intention, la fraîcheur, la fiabilité historique (EWMA), la latence observée et le coût. Aucune source n'est interrogée systématiquement.
3. **Récupération parallèle** : multi-requêtes (expansion), token buckets par fournisseur, retries avec backoff, deadline globale, annulation, cache TTL.
4. **Classement** : fusion par URL canonique, déduplication exacte et quasi-dupliquée, BM25, similarité vectorielle, RRF, fraîcheur, qualité de source, consensus multi-fournisseurs, pénalité de diversité de domaine.
5. **Enrichissement optionnel** : extraction du contenu des meilleurs résultats.
6. **Optimisation** : Markdown ou JSON, budget de tokens, pagination, citations, avertissement « contenu non fiable ».

## 4. Recherche approfondie (`research`)

1. Décomposition en sous-requêtes qui préservent le sujet complet.
2. Exécution parallèle de la première vague.
3. Détection de lacunes (termes absents des résultats).
4. Requêtes ciblées de suivi, bornées par le temps et la profondeur.
5. Classement global et déduplication.
6. Vérification : clusters de sources indépendantes (les copains syndiqués comptent une fois), corroboration, contradictions heuristiques.
7. Synthèse **extractive** avec citations et limites explicites. Aucun texte inventé.

## 5. Crawler

- Découverte par `robots.txt` (directives `Sitemap`), `sitemap.xml`, index de sitemaps, puis liens de la page de départ.
- File de priorité (profondeur, type de chemin, pertinence).
- Limites strictes : `max_pages`, `max_depth`, patterns include/exclude, même domaine.
- `robots.txt` respecté, délai par hôte, concurrence bornée.
- Déduplication des URLs canoniques et des pages quasi identiques.
- État persisté (`crawl_<job_id>.json`) : reprise après interruption.
- `web_map` pour découvrir les URLs sans tout crawler.

## 6. Données privées

- Index séparé (`private`) : jamais mélangé aux résultats publics.
- Racines autorisées (`OUTSEARCH_PRIVATE_ROOTS`) ; sinon espace de travail et répertoire de données uniquement.
- Extensions filtrées, taille maximale, extraction PDF/HTML/Markdown/code.
- `index_documents`, `index_repository`, `private_search`.

## 7. Décisions techniques

- **Python 3.11+**, asyncio, aiohttp : maîtrise fine des timeouts, annulation, résolution DNS.
- **SDK MCP officiel 2.x** (`MCPServer`) : conformité protocole plutôt qu'un serveur maison.
- **Pas de base vectorielle obligatoire** : index JSON local ; Qdrant optionnel.
- **Pas de modèle neuronal obligatoire** : embeddings hash déterministes ; BGE-M3 branchable.
- **Sécurité par défaut** : SSRF bloqué, réseau privé interdit sauf autorisation explicite, contenu web traité comme non fiable.

## 8. Latence, cache et résilience (upgrade d'ingénierie)

### Profils et propagation des budgets

`SearchConfig.profile()` renvoie un `SearchProfile` immuable selon `OUTSEARCH_MODE` :

| Mode | total | découverte | extraction | sources | expansion | early return |
|---|---|---|---|---|---|---|
| fast | 2,5 s | 1,8 s | 0,6 s | 3 | non | 6 |
| balanced | 8 s | 5 s | 2,5 s | 5 | oui | 8 |
| deep | 25 s | 15 s | 8 s | 8 | oui | désactivé |

Le budget de découverte est passé à `ParallelRetrievalEngine.retrieve(deadline_s=...)`, le budget d'extraction borne `_enrich()` via `asyncio.wait_for`.

### Hedged requests

Dès que `early_return_results` résultats uniques dépassent `early_return_min_score`, le moteur annule (`Task.cancel()`) toutes les tâches en vol et rend la main. Un délai de grâce (`hedge_grace_s`) évite de couper les réponses imminentes.

### Cache multi-niveaux

- **N1 RAM** : `TTLCache` (LRU + TTL) pour les réponses fournisseurs identiques et les payloads.
- **N2 disque** : `DiskCache` SQLite (WAL, `synchronous=NORMAL`, `busy_timeout`) indexé par URL canonique, avec `ETag`/`Last-Modified`. TTL frais + TTL périmé, **stale-while-revalidate** : la copie périmée est servie immédiatement et un rafraîchissement silencieux est lancé.
- I/O disque exécutées via `asyncio.to_thread` : la boucle asyncio n'est jamais bloquée.

### Circuit breaker

`CircuitBreaker` par fournisseur : fenêtre glissante de 20 requêtes, ouverture après N échecs consécutifs (`OUTSEARCH_BREAKER_FAILURES`, défaut 3), cooldowns exponentiels (30 s, 2 min, 10 min), sonde unique en half-open. Le routeur exclut les fournisseurs ouverts et les expose dans `health()`.

### SearXNG

`SearXNGProvider` accepte plusieurs instances (`OUTSEARCH_SEARX_URLS`), tourne en round-robin, met en cooldown par instance selon le code (403 → 600 s, 429 → 120 s, transport/5xx → 30 s) et transmet `categories` + `language`.

### Plugins et extras

`outsearch/plugins.py` sonde les capacités (`browser`, `pdf`, `vector`, `server`) à l'appel ; une capacité absente produit un message actionnable au lieu d'un crash. Les extras sont déclarés dans `pyproject.toml` (`browser`, `pdf`, `vector`, `crawl`, `all`).

### Accélération Rust optionnelle

`rust/outsearch_core` (PyO3, abi3-py311) expose quatre fonctions pures : `bm25_scores`, `dedupe_indices`, `clean_html`, `chunk_text`. `outsearch/rust_accel.py` bascule automatiquement sur Python si le wheel est absent ou lève (`OUTSEARCH_DISABLE_RUST=1` pour le forcer). Le réseau, asyncio, MCP et l'orchestration restent en Python.

### Benchmark replay

`outsearch/benchmarks/replay.py` : cassettes JSONL (clé = méthode + URL normalisée + hash du corps), `Recorder` (live) et `ReplayTransport` (hors ligne). Le `Fetcher` s'y branche via `OUTSEARCH_REPLAY` / `OUTSEARCH_RECORD`.

## 9. Limites connues (v1)

- Pas de LTR ni de cross-encoder embarqué.
- Pas de crawl distribué multi-nœuds.
- Les moteurs HTML gratuits peuvent limiter le débit ou renvoyer des challenges.
- La synthèse de `research` est extractive, pas générative.
- L'index privé est local mono-processus.
