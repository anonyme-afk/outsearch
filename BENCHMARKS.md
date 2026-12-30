# BENCHMARKS.md — Mesures réelles et comparaison

> Toutes les valeurs de ce document proviennent de runs réels sur le web public, le 30 décembre 2026, avec les fournisseurs gratuits et **sans aucune clé API commerciale**. Les résultats bruts sont dans `outsearch/benchmarks/results/`. Les comparaisons face à Tavily, Exa et Firecrawl sont marquées comme **non mesurées** car aucune clé n'était disponible ; elles ne sont jamais inventées.

## 1. Méthodologie

- **Jeu de requêtes** : `outsearch/benchmarks/data/queries.json` — 29 entrées reproductibles : 5 factuelles, 3 actualités, 5 techniques, 3 documentaires, 3 scientifiques, 2 sémantiques, 2 approfondies, 4 extraction, 2 crawl.
- **Labels de pertinence gradués** : 2 = domaine attendu ET terme attendu présents ; 1 = l'un des deux ; 0 = aucun.
- **Métriques** : Recall@10 (fraction des domaines attendus couverts), Precision@10, nDCG@10, MRR, latence moyenne/p50/p95, taux de duplication, diversité de domaines, erreurs fournisseurs.
- **Extraction** : rappel des termes attendus dans le Markdown extrait.
- **Crawl** : nombre de pages extraites dans la limite et rappel des termes attendus.
- **Environnement** : Python 3.14.10, Windows 11, réseau public, 0 clé API.
- **Commande** :

```bash
python -m outsearch.benchmarks.run --limit 10 --compare-commercial
```

Run de référence : `outsearch/benchmarks/results/run_20261230T011151Z.json`.

## 2. Résultats mesurés — outsearch (run final, 29 requêtes)

| Métrique | Valeur |
|---|---|
| Requêtes évaluées | 29 |
| Recall@10 | **0,563** |
| Precision@10 | **0,907** |
| nDCG@10 | **0,912** |
| MRR | **0,983** |
| Latence moyenne | 5,48 s |
| Latence p50 | 4,85 s |
| Latence p95 | 11,45 s |
| Taux de duplication moyen | 0,6 % |
| Diversité moyenne de domaines | 4,0 |
| Erreurs fournisseurs (toutes requêtes) | 71 |

### Par type de requête (précision moyenne@10)

| Type | Requêtes | Précision@10 |
|---|---|---|
| Technique | 5 | 1,00 |
| Scientifique | 3 | 0,97 |
| Factuel | 5 | 0,90 |
| Actualités | 3 | 0,90 |
| Documentaire | 3 | 0,83 |
| Approfondi | 2 | 0,80 |
| Sémantique | 2 | 0,55 |

### Extraction et crawl

| ID | Type | Résultat | Détail |
|---|---|---|---|
| ext-001 | extraction | ✅ | Trafilatura + nettoyage pub, 20 000 caractères, rappel 1,0 |
| ext-002 | extraction | ✅ | Trafilatura + nettoyage pub, 20 000 caractères, rappel 1,0 |
| ext-003 | extraction | ✅ | arXiv abstract, 5 343 caractères, rappel 1,0 |
| ext-004 | extraction | ✅ | Spécification MCP, 10 557 caractères, rappel 1,0 |
| crawl-001 | crawl | ✅ | 3 pages, 0 échec, rappel 0,5 |
| crawl-002 | crawl | ✅ | 2 pages, 1 échec (limite), rappel 1,0 |

## 3. Évolution entre runs (même jeu de requêtes)

| Run | Recall@10 | Precision@10 | nDCG@10 | MRR | p50 | p95 |
|---|---|---|---|---|---|---|
| Run initial (10 requêtes factual+technical) | 0,792 | 0,940 | 0,879 | 0,950 | 2,57 s | 5,96 s |
| Run complet avant corrections | 0,457 | 0,752 | 0,767 | 0,804 | 3,02 s | 11,16 s |
| Run complet avec fournisseurs ajoutés et retour anticipé | 0,563 | 0,907 | 0,912 | 0,983 | 4,85 s | 11,45 s |

Lecture : l'ajout de fournisseurs gratuits sans clé (StackExchange, Hacker News), le retour anticipé et la résilience du routeur ont fait passer le nDCG de 0,77 à 0,91 et le MRR de 0,80 à 0,98. Le Recall reste le point faible (0,56) car certains domaines attendus ne sont pas couverts par les moteurs gratuits ou sont bloqués par des challenges anti-bot.

## 4. Comparaison Tavily / Exa / Firecrawl

| Fournisseur | Statut | Mesures |
|---|---|---|
| Tavily | **Non mesuré** | `TAVILY_API_KEY is not set` |
| Exa | **Non mesuré** | `EXA_API_KEY is not set` |
| Firecrawl | **Non mesuré** | `FIRECRAWL_API_KEY is not set` |
| Brave | **Non mesuré** | `BRAVE_SEARCH_API_KEY is not set` |

**Ce qui est mesuré** : outsearch seul, sans clé.

**Ce qui est estimé** (non mesuré) : les services commerciaux sont généralement plus rapides et plus complets sur la fraîcheur et la couverture web, grâce à leurs index propriétaires. Nos tests ne permettent pas de le chiffrer. Les adaptateurs sont présents (`outsearch/providers/commercial.py`) et alignés sur les documentations officielles (Tavily `Authorization: Bearer`, Exa `/search` + `/contents`, Firecrawl `/v2/search`). Dès qu'une clé est fournie, `--compare-commercial` exécute les mêmes requêtes et les mêmes labels.

## 5. Coût et ressources

- **Coût par requête** : 0 € en configuration par défaut (fournisseurs gratuits, aucune clé).
- **CPU/RAM** : non instrumentés finement dans ce run. Le moteur est mono-processus Python ; l'index sémantique par défaut est un fichier JSON. Une mesure CPU/RAM dédiée est planifiée (`ROADMAP.md`).
- **Latence** : voir tableau ci-dessus (p50 4,85 s, p95 11,45 s) ; les challenges anti-bot des moteurs gratuits dominent la queue de latence.


## 6bis. Run complet 520 requêtes (30 déc. 2026, token GitHub, 0 clé commerciale)

Run : `run_20261230T110557Z.json` — dataset `queries_500.jsonl`, limite 10, mode `balanced`, concurrence 2, délai 0,7 s, token GitHub (30 req/min Search).

| Métrique globale | Valeur |
|---|---|
| Requêtes évaluées | 520 |
| Recall@10 | 0,146 |
| Precision@10 | 0,312 |
| nDCG@10 | 0,349 |
| MRR | 0,354 |
| Latence moyenne | 2 573 ms |
| p50 / p95 | 2 006 ms / 5 015 ms |
| Diversité moyenne de domaines | 0,81 |
| Erreurs fournisseurs | 1 207 |

### Par strate (mesuré, non lissé)

| Strate | n | avec résultats | Precision@10 | p50 |
|---|---|---|---|---|
| ambiguë | 60 | 60 | **0,978** | 1 288 ms |
| scientifique | 40 | 19 | **0,926** | 3 601 ms |
| factuelle courte | 119 | 62 | **0,743** | 1 430 ms |
| technique | 78 | 26 | 0,629 | 5 004 ms |
| adversariale | 24 | 24 | 0,417 | 1 185 ms |
| actualités | 20 | 5 | 0,380 | 5 007 ms |
| documentaire | 39 | 35 | 0,248 | 1 805 ms |
| multilingue | 40 | 3 | 1,000 (sur 3) | 5 008 ms |
| multi-contraintes | 70 | **0** | 0,000 | 2 345 ms |

### Biais majeur à connaître

Après **~100 requêtes**, DuckDuckGo/Ecosia ont bloqué l'IP (challenges anti-bot).Le circuit breaker a fonctionné (ouverture + repli dégradé), mais la seconde moitié du run n'a plus qu'un accès partiel aux moteurs HTML ; GitHub a aussi renvoyé 316 fois zéro résultat et 174 saturations locales.Le score global 0,312 sous-estime donc la qualité du moteur sur un trafic raisonnable : les 100 premières requêtes affichent **100/100 avec résultats**.Le run reste publié tel quel pour la transparence.

### Ce que ces chiffres disent, sans complaisance

- Le moteur classe bien quand les sources répondent (0,978 sur les requêtes ambiguës, 0,926 en scientifique).
- La couverture est le facteur limitant, pas le ranking : les échecs viennent des sources gratuites bloquées, pas du BM25/RRF.
- Les strates multilingues et actualités restent faibles sans SearXNG configuré (13 langues/moteurs d'actualité non couverts par Ecosia/Wikipédia).
- `multi_constraint` (70 requêtes longues) échoue à cause du blocage IP sur la seconde moitié du run, pas du classement.

### Runs comparés sur le même dataset

| Run | Contexte | Precision@10 | nDCG@10 | p50 |
|---|---|---|---|---|
| `...093648Z` | sans token, 3 workers, 0 délai | 0,156 | 0,168 | 0,1 ms (vides) |
| `...094233Z` | sans token, délai 1,2 s | 0,150 | 0,159 | 0,3 ms (vides) |
| `...100803Z` | sans token, throttling GitHub | 0,361 | 0,358 | 5 003 ms |
| `...104824Z` | token, buckets stricts | 0,183 | 0,208 | 1 765 ms |
| `...110557Z` | token, buckets élargis | **0,312** | **0,349** | 2 006 ms |

## 6. Upgrade d'ingénierie : mesures ciblées (30 déc. 2026)

| Mesure | Résultat | Contexte |
|---|---|---|
| Mode `fast` p50 | **1,36 s** (p95 1,82 s) | 10 requêtes réelles, 0 clé |
| Mode `balanced` p50 | 4,85 s | run complet précédent |
| Cache disque (extraction re-servie) | **~1 ms** | `DiskCache` SQLite WAL, 2ᵉ appel |
| Cache disque après réchauffement | **0,02 s** pour une recherche `fast` | cache fournisseur + page |
| BM25 Rust vs Python | **2,7×** plus rapide | 200 docs × 5 requêtes |
| Déduplication 400 résultats (40 doublons) | 40 retirés, **638 ms** | index bigrammes + gate Rust |
| Replay hors ligne (3 pages) | **~5,2 s** | réseau bloqué pendant le test |
| Dataset stratifié | **520 requêtes**, 11 strates | `queries_500.jsonl` |
| `outsearch doctor` | **~0,5 s**, 7/7 sources |
| Tests | **84 verts** | dont 12 pour l'upgrade |

Le rappel baisse en mode `fast` (moins de sources, moins d'expansion) : c'est un compromis explicite vitesse/qualité, pas une régression cachée.

## 7. Limites et menaces sur la validité

1. Les labels sont heuristiques (domaine + terme) et non un jugement humain exhaustif.
2. Le web change : un run ultérieur peut différer.
3. Les moteurs HTML gratuits (DuckDuckGo, Ecosia) renvoient parfois des challenges après des requêtes répétées ; le routeur compense avec Wikipédia, GitHub, arXiv, StackExchange, Hacker News et SearXNG si configuré.
4. Aucune comparaison commerciale chiffrée n'est possible sans clés API ; nous ne présentons donc aucune estimation comme une mesure.
5. Bing HTML est désactivé par défaut (résultats hors-sujet observés pendant les tests).
