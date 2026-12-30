# ROADMAP.md

## v0.1.0 — livrée (moteur fonctionnel)

- [x] Query intelligence (intention, fraîcheur, complexité)
- [x] Routeur adaptatif avec fiabilité EWMA et sélection multi-fournisseurs
- [x] Récupération parallèle asynchrone (retry, timeout, rate limit, cache, annulation)
- [x] Fournisseurs gratuits : DuckDuckGo, Ecosia, Wikipédia, GitHub, arXiv, SearXNG
- [x] Adaptateurs commerciaux optionnels : Tavily, Exa, Firecrawl, Brave
- [x] Ranking hybride BM25 + dense + RRF + fraîcheur + qualité + diversité
- [x] Déduplication exacte et quasi-dupliquée
- [x] Extraction HTML/JS/PDF/JSON/Markdown avec fallback
- [x] Crawler borné avec sitemap, robots.txt, reprise
- [x] Recherche sémantique locale
- [x] Recherche récursive avec synthèse sourcée extractives
- [x] Vérification de sources et contradictions heuristiques
- [x] Optimiseur de contexte LLM (Markdown/JSON, tokens, pagination)
- [x] Index privé isolé
- [x] Serveur MCP (19 outils, stdio + HTTP)
- [x] Tests unitaires et d'intégration
- [x] Benchmark reproductible

## v0.2 — qualité de retrieval

- [ ] Cross-encoder reranking optionnel (modèle local, ex. bge-reranker)
- [ ] Embeddings BGE-M3 branchables via sentence-transformers
- [ ] Qdrant comme backend vectoriel optionnel de production
- [ ] Apprentissage des poids de ranking à partir des benchmarks
- [ ] Calibration des scores (sans les présenter comme probabilités)
- [ ] Détection de langue et routage multilingue amélioré
- [ ] Cache Redis partagé multi-processus

## v0.3 — crawler et index

- [ ] Crawl distribué (file partagée, workers)
- [ ] Index web incrémental persistant
- [ ] Support Common Crawl pour un index souverain
- [ ] Extraction de tableaux structurés et de données JSON-LD avancée
- [ ] Détection de similarité sémantique à grande échelle (MinHash/SimHash)

## v0.4 — recherche approfondie

- [ ] Décomposition de questions par LLM local optionnel
- [ ] Graphe d'entités et de sources
- [ ] Synthèse générative strictement ancrée (avec citations obligatoires)
- [ ] Détection de contradictions par NLI
- [ ] Suivi de fraîcheur et de mises à jour

## v1.0 — production

- [ ] Observabilité (métriques Prometheus, traces OpenTelemetry)
- [ ] Authentification OAuth pour déploiements multi-utilisateurs
- [ ] Isolation sandbox du navigateur
- [ ] Chiffrement au repos de l'index privé
- [ ] Tests de charge et SLO documentés
- [ ] Publication PyPI et image Docker signée
