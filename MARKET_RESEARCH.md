# MARKET_RESEARCH.md — Analyse technique et marché

> Document de recherche qui a guidé les décisions d'architecture d'outsearch.
> Les affirmations sur les services commerciaux sont basées sur leurs documentations officielles consultées le 30 décembre 2026 (Tavily, Exa, Firecrawl, MCP). Les mesures de performances propres à outsearch figurent dans `BENCHMARKS.md` et distinguent toujours mesuré / estimé.

## 1. Périmètre et méthode

Objectif : construire un moteur de recherche et d'intelligence web pour agents IA, open source, auto-hébergeable, sans abonnement obligatoire, exposé via MCP.

Méthode :
1. Lecture des documentations officielles (Tavily, Exa, Firecrawl, MCP 2025-11-25).
2. Étude des briques open source (SearXNG, Crawl4AI, Trafilatura, Qdrant, BGE-M3).
3. Vérification des licences et des coûts d'exploitation.
4. Implémentation de prototypes mesurés localement.
5. Décision : intégrer, adapter ou remplacer.

## 2. Tavily

**Fonctionnement.** API de recherche orientée agents : `/search`, `/extract`, `/crawl`, `/map`, et une offre de recherche approfondie. Authentification `Authorization: Bearer tvly-...`. Paramètres notables : `search_depth` (`basic`, `advanced`, `fast`, `ultra-fast`), `topic` (`general`, `news`, `finance`), `time_range`, `include_domains` avec `chunk`/`prefer`, `include_raw_content`, `include_published_date`.

**Forces.** Très bonne ergonomie pour les agents, réponses synthétiques, couverture large, extraits déjà calibrés pour les LLM.

**Limites.** Service propriétaire, coût par crédit (advanced = 2 crédits), dépendance externe, pas d'auto-hébergement.

**Décision outsearch.** Adaptateur optionnel (`TavilyProvider`) pour benchmark et fallback. Non requis. Notre moteur reproduit l'idée d'extraits calibrés avec l'optimiseur de contexte et le routage adaptatif.

## 3. Exa

**Fonctionnement.** Recherche neuronale + mots-clés, `/search` et `/contents`. `type` (`auto`, `fast`, `deep`, `lite`), `numResults`, `contents.highlights`, `contents.text`, `includeDomains`, `excludeDomains`, `maxAgeHours`, `livecrawlTimeout`. `/contents` accepte `urls` ou `ids` de façon interchangeable.

**Forces.** Excellente recherche sémantique, contenu de page propre, highlights pertinents, bonne couverture de la longue traîne.

**Limites.** Propriétaire, coût par requête, index non maîtrisé, pagination absente côté Search (il faut lancer plusieurs recherches).

**Décision outsearch.** Adaptateur optionnel (`ExaProvider`). Notre moteur implémente sa propre recherche sémantique (embeddings hash déterministes + BM25 + RRF) et peut être branché sur BGE-M3.

## 4. Firecrawl

**Fonctionnement.** `/v2/search`, `/v2/scrape`, `/v2/crawl`, `/v2/map`. `/search` renvoie des résultats dans `data.web`, `data.news`, etc., avec `sources` (`web`, `news`, `papers`), `limit` par source, `scrapeOptions`, `highlights`. Le scrape produit du Markdown.

**Forces.** Excellent scraping, bonne gestion du JavaScript, sortie Markdown propre, crawl et map.

**Limites.** Propriétaire, coût par page/scrape, dépendance à leur infrastructure, limites de crédits.

**Décision outsearch.** Adaptateur optionnel (`FirecrawlProvider`) aligné sur `/v2/search`. Notre moteur fournit sa propre extraction multi-méthodes (Trafilatura, readability, fallback HTML, Playwright, PDF) et son propre crawler.

## 5. SearXNG

**Fonctionnement.** Méta-moteur open source (AGPL) agrégeant de nombreux moteurs. API JSON activable, auto-hébergeable, personnalisable.

**Forces.** Gratuit, auto-hébergé, pas de clé, grande couverture via agrégation, respect de la vie privée.

**Limites.** Dépend de la qualité des moteurs amont, certaines instances bloquent le JSON, latence variable, qualité hétérogène.

**Décision outsearch.** Intégré comme fournisseur de première classe (`SearXNGProvider`) quand `OUTSEARCH_SEARX_URL` est configuré. Fourni dans `docker-compose.yml`.

## 6. Common Crawl

**Fonctionnement.** Corpus massif de pages web crawlées, accessible via S3 et index. Nécessite un traitement lourd (WARC, extraction, indexation).

**Forces.** Couverture historique immense, gratuit, utile pour un index web complet.

**Limites.** Fraîcheur limitée, volume énorme, coût de stockage/calcul, qualité variable, pas adapté à une installation légère.

**Décision outsearch.** Non intégré à la v1 (coût d'exploitation hors périmètre d'un serveur auto-hébergé léger). Documenté comme extension future pour un index web souverain.

## 7. Crawl4AI

**Fonctionnement.** Bibliothèque Python de crawling/scraping pour LLM, basée sur Playwright, sortie Markdown, extraction structurée.

**Forces.** Bonne extraction JS, API simple, orientée LLM.

**Limites.** Dépendance Playwright lourde, qualité variable selon les pages, licence à vérifier selon versions.

**Décision outsearch.** Non utilisé comme dépendance obligatoire. Notre crawler et notre extracteur implémentent les mêmes capacités avec Playwright optionnel.

## 8. Trafilatura

**Fonctionnement.** Extraction de contenu principal (articles, docs) avec sortie texte/Markdown/JSON, métadonnées, liens.

**Forces.** Excellente précision sur articles et documentation, légère, licence Apache 2.0, activement maintenue.

**Limites.** Moins bon sur pages JS lourdes, peut être trop agressif sur certains layouts.

**Décision outsearch.** Intégré comme extracteur principal, avec fallback readability et HTML.

## 9. Qdrant

**Fonctionnement.** Base vectorielle open source (Apache 2.0), filtrage par payload, recherche hybride sparse/dense, API REST/gRPC.

**Forces.** Performant, filtrage riche, déploiement Docker simple, bonne communauté.

**Limites.** Service supplémentaire à exploiter, surdimensionné pour un petit corpus privé.

**Décision outsearch.** Support optionnel documenté ; l'index local JSON est le défaut pour rester sans dépendance. L'interface `SemanticIndex` permet le remplacement.

## 10. BGE-M3

**Fonctionnement.** Modèle d'embeddings multilingue (dense, sparse, multi-vecteurs) de BAAI, très utilisé en retrieval.

**Forces.** Multilingue, bonnes performances, open source.

**Limites.** Poids du modèle, coût CPU/GPU, téléchargement nécessaire, licence à vérifier.

**Décision outsearch.** Non embarqué par défaut (pour rester léger et hors-ligne). L'embedder par défaut est un vectoriseur hash déterministe ; l'interface permet de brancher BGE-M3.

## 11. Architectures et algorithmes

- **BM25** : intégré, implémentation pure Python, paramètres k1/b configurables.
- **Hybrid Search** : BM25 + similarité vectorielle + RRF, avec poids configurables.
- **Neural Retrieval** : seam prévu (embedder remplaçable).
- **Reciprocal Rank Fusion** : intégré, k configurable.
- **Learning to Rank** : non implémenté en v1 ; les signaux sont exposés pour un futur LTR.
- **Cross-Encoder Reranking** : non embarqué (coût modèle) ; seam prévu.
- **Query Expansion** : déterministe, préserve le sujet complet.
- **Web Indexing** : index privé local + index sémantique.
- **Distributed Crawling** : crawler asynchrone borné, état persisté ; distribution non implémentée en v1.

## 12. Benchmarks et évaluation

Métriques retenues : Recall@K, Precision@K, nDCG@K, MRR, latence p50/p95, taux de duplication, diversité de domaines, couverture. Les labels de pertinence sont gradués (2 = domaine + terme, 1 = l'un des deux, 0 = aucun) et documentés dans `outsearch/benchmarks/metrics.py`.

Les comparaisons commerciales ne sont exécutées que si les clés API existent ; sinon le benchmark indique `status: skipped` sans inventer de chiffres.

## 13. Synthèse des décisions

| Brique | Décision | Justification |
|---|---|---|
| Tavily | Adaptateur optionnel | Benchmark/fallback, jamais requis |
| Exa | Adaptateur optionnel | Benchmark/fallback, jamais requis |
| Firecrawl | Adaptateur optionnel | Benchmark/fallback, jamais requis |
| SearXNG | Intégré (optionnel via URL) | Gratuit, auto-hébergé |
| Common Crawl | Non intégré v1 | Coût d'exploitation trop élevé |
| Crawl4AI | Non dépendance | Remplacé par notre crawler |
| Trafilatura | Intégré | Précision, licence Apache |
| Qdrant | Optionnel | Défaut local sans dépendance |
| BGE-M3 | Non embarqué | Poids ; interface remplaçable |

## 14. Limites assumées

- Les moteurs HTML gratuits (DuckDuckGo, Ecosia) peuvent renvoyer des challenges anti-bot ; le routeur dégrade proprement et privilégie les sources saines.
- Bing HTML a renvoyé des résultats hors-sujet lors des tests : désactivé par défaut, activable via `OUTSEARCH_BING_ENABLED=true`.
- Les mesures de qualité dépendent du web réel à la date du run ; elles sont reproductibles via le harnais fourni.
- Aucun service commercial n'a été testé sans clé API ; les comparaisons sont donc explicitement marquées comme non mesurées lorsqu'elles manquent.
