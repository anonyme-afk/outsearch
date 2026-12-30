# Checklist de livraison — outsearch v0.1.0

| Critère | Statut | Preuve / limite |
|---|---|---|
| Le serveur MCP démarre | ✅ | `outsearch --transport stdio` et `streamable-http` testés |
| Claude Code peut se connecter | ✅ (protocole vérifié) | Client MCP officiel stdio + HTTP testé ; commande `claude mcp add` documentée |
| Les outils sont découvrables | ✅ | 19 outils listés via `tools/list`, schémas JSON stricts |
| Une recherche web réelle fonctionne | ✅ | `web_search` via DuckDuckGo/Ecosia/Wikipédia/GitHub/arXiv/StackExchange/HN |
| L'extraction réelle fonctionne | ✅ | HTML (Trafilatura), PDF (pypdf), arXiv, Wikipédia, spécification MCP |
| Le crawl fonctionne avec ses limites | ✅ | Test serveur local + crawl docs.python.org et modelcontextprotocol.io |
| Les résultats sont sourcés | ✅ | URL, domaine, date, extrait, retrieval timestamp, citations |
| Les erreurs sont gérées | ✅ | Erreurs typées, `isError`, dégradation par fournisseur |
| Les tests passent | ✅ | 61 tests pytest verts |
| La documentation permet une installation autonome | ✅ | README, docs/INSTALL.md, docs/MCP_CLAUDE_CODE.md |
| Docker Compose fonctionne | ⚠️ non vérifié ici | Docker absent de l'environnement de build ; fichiers fournis et cohérents |
| Fonctionnalités non implémentées signalées | ✅ | README « Limites », ROADMAP.md, INNOVATIONS.md |

## Ce qui est réellement mesuré

- Benchmark : 29 requêtes, Recall@10 0,563, Precision@10 0,907, nDCG@10 0,912, MRR 0,983, latence p50 4,85 s / p95 11,45 s (run `run_20261230T011151Z.json`).
- Extraction : 4/4 pages avec rappel de termes 1,0.
- Crawl : 3 pages / 2 pages, 0 et 1 échec.
- MCP stdio : 19 outils, recherche réelle, SSRF bloqué (`isError=true`).
- MCP HTTP : `/health` 200, non authentifié 401, session MCP 2025-11-25, 19 outils.

## Ce qui n'est pas mesuré

- Tavily, Exa, Firecrawl, Brave : aucune clé API disponible → `skipped` explicite, aucune comparaison chiffrée inventée.
- Docker Compose : aucun démon Docker dans l'environnement de build.
- Claude Code lui-même : non installé ici ; la connexion est vérifiée avec le client MCP officiel et la configuration documentée.
- CPU/RAM fins : non instrumentés dans ce run.

## Ce qui n'est pas implémenté en v1

- Cross-encoder reranking, LTR entraîné.
- Embeddings BGE-M3 embarqués (interface remplaçable ; hash déterministe par défaut).
- Backend Qdrant actif (index JSON local par défaut).
- Crawl distribué.
- Synthèse générative (la recherche est extractive, par choix de fiabilité).
- Sandbox noyau du navigateur, chiffrement au repos.
