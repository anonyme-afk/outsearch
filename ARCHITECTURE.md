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

## 8. Limites connues (v1)

- Pas de LTR ni de cross-encoder embarqué.
- Pas de crawl distribué multi-nœuds.
- Les moteurs HTML gratuits peuvent limiter le débit ou renvoyer des challenges.
- La synthèse de `research` est extractive, pas générative.
- L'index privé est local mono-processus.
