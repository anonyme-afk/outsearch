# AUDIT.md — Revue complète et corrections (30 décembre 2026)

Audit du dépôt `outsearch` v0.1.0 : bugs, trous de sécurité, qualité, cohérence documentaire. Chaque correction est couverte par un test de non-régression dans `tests/test_audit_regressions.py` (sauf mention contraire).

## 1. Bugs corrigés

| # | Défaut | Impact | Correction |
|---|---|---|---|
| 1 | `robots.txt` : `can_fetch(agent) or can_fetch("*")` | Un `Disallow: /` pour `*` était annulé par la règle agent, autorisant le crawl de sites interdits | Seul `can_fetch(self.user_agent, url)` est utilisé (le plus spécifique gagne) |
| 2 | Clone Git sans protection SSRF | `index_repository("https://127.0.0.1/...")` pouvait atteindre un dépôt interne ou les métadonnées cloud | Validation syntaxique + résolution DNS + refus des adresses privées, HTTP en clair et SSH |
| 3 | Pagination `web_search(page=2)` inutilisable | Le `limit` coupait les résultats avant le découpage : page 2 vide | Récupération d'un pool plus large quand `page > 1`, puis découpage par l'optimiseur |
| 4 | `total_results` faux en JSON paginé | `total_results` reflétait la tranche, pas le total | Le total réel est passé explicitement à l'optimiseur |
| 5 | `crawl_status` d'un job de recherche terminé | `ResearchReport.__dict__` non sérialisable (dataclass `slots`) | Utilisation du sérialiseur `_research_dict` |
| 6 | Job terminé sans résultat | Restait « completed » avec `has_result: false` | Signalé `failed` avec message explicite |
| 7 | Règles Adblock `||domaine/chemin^` | Le chemin était ignoré (blocage du domaine entier) | Matching domaine + chemin |
| 8 | Tokenisation BM25 sans accents | « résumé » n'était pas tokenisé comme un mot | Regex Unicode `[a-z0-9à-öø-ÿ]` |
| 9 | Déduplication O(n²) | Lente sur les gros lots | Pré-filtre par shingle de 4 tokens avant comparaison |
| 10 | `search_similar` répétait le sujet | Requête effective redondante | Seuls les mots-clés absents de la requête sont ajoutés |
| 11 | API REST sans authentification | Ouverte même quand `OUTSEARCH_BEARER_TOKEN` est défini pour MCP | Bearer obligatoire sur `/v1/*`, `/health` public |
| 12 | Comparaison de jeton non constante | Timing attack théorique sur l'auth HTTP | `hmac.compare_digest` |
| 13 | Progression des jobs figée | `progress` restait « running » après complétion | Statuts `completed`/`failed`/`cancelled` propagés |
| 14 | Timeout fournisseur trop agressif (7 s) | DuckDuckGo et arXiv tronqués alors qu'ils répondent en 8-10 s | Retour à 12 s, le retour anticipé (grâce 4 s) borne la latence |
| 15 | Annulation d'un job avant démarrage | Coroutine jamais attendue (fuite + avertissement Python) | Coroutine fermée proprement, statut/progression `cancelled` |

## 2. Nettoyage

- 53 erreurs Ruff corrigées automatiquement (imports morts, tri, alias `datetime.UTC`).
- `ruff check outsearch tests` : **All checks passed**.
- Aucun motif dangereux (`eval`, `exec`, `shell=True`, `verify=False`, pickle, `except:` nu).

## 3. Vérifications effectuées

- `python -m pytest` : **69 tests verts** (61 + 8 tests de non-régression).
- Annulation de job testée avant et après démarrage, sans fuite de coroutine.
- Serveur MCP stdio : 19 outils, schémas présents, `block_ads` par défaut `true` sur `web_extract`, `batch_extract`, `web_scrape`, `web_crawl`.
- `private_search` synchrone : retour en 0,05 s.
- Extraction réelle avec `block_ads` : `trafilatura+adclean`, fallback testé.
- `web_map`, `verify_sources(urls=...)`, crawl `example.com` avec et sans `block_ads`.
- Job de recherche asynchrone : statut, progression, résultat complet.
- `semantic_search` : signaux `semantic_similarity` présents.

## 4. Documentation officielle consultée (30 décembre 2026)

- Tavily Search API : `Authorization: Bearer`, `search_depth` (`basic`/`advanced`/`fast`/`ultra-fast`), `time_range`, `include_published_date`, `include_domains` (restrict/prefer).
- Exa Search API : `x-api-key` ou `Authorization: Bearer`, types `auto`, `lite`, `deep-lite`, `deep`, `deep-reasoning`, `contents.highlights`.
- Firecrawl Search API : `/v2/search`, `sources` (`web`, `news`, `papers`), `scrapeOptions`, `data.web`.
- SearXNG : `/search` GET/POST, `format=json`, `pageno`, `categories`.
- MCP 2025-11-25 : JSON-RPC 2.0, `tools/list`, `tools/call`, `inputSchema`, `structuredContent`, `isError`.

Les adaptateurs du dépôt sont alignés sur ces spécifications. Aucune clé API n'étant disponible, les services commerciaux restent **non mesurés** (voir `BENCHMARKS.md`).

## 5. Limites restantes assumées

- Les moteurs HTML gratuits peuvent renvoyer des challenges anti-bot ; le routeur dégrade proprement.
- Pas de cross-encoder, LTR, BGE-M3 embarqué ni crawl distribué (voir `ROADMAP.md`).
- Docker Compose fourni mais non exécuté dans cet environnement (Docker absent).
- La détection de contradictions reste heuristique (numérique + polarité).
