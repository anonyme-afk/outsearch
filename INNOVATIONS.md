# INNOVATIONS.md — avantage technologique réel

Chaque innovation ci-dessous répond à un problème identifié, est implémentée dans le code, et peut être évaluée avec le harnais de benchmarks. Aucune n'est revendiquée comme « innovante » sans mécanisme vérifiable.

## 1. Adaptive Retrieval Budgeting (retour anticipé pondéré par la pertinence)

**Problème.** Avec plusieurs fournisseurs hétérogènes (gratuits, lents, parfois bloqués), attendre la fin de toutes les tâches fait exploser la latence p95 pour un gain marginal.

**Solution.** Le moteur de récupération parallèle rend la main dès que des résultats pertinents existent, en accordant une fenêtre de grâce bornée (4 s) aux tâches encore en cours, puis annule les tâches restantes. La deadline globale reste un garde-fou.

**Implémentation.** `outsearch/retrieval/parallel.py` (`first_result_at`, `grace`).

**Effet mesuré (local, 2 requêtes techniques).** Latence : 16,9 s → 4,6 s et 3,3 s → 4,1 s, avec un nombre de résultats équivalent ou supérieur. Mesure reproductible via le benchmark.

## 2. Query Strategy Selection (routage adaptatif multi-signaux)

**Problème.** Interroger toutes les sources pour chaque requête coûte cher et dégrade la pertinence (bruit).

**Solution.** Un routeur choisit un sous-ensemble de fournisseurs selon l'intention, la fraîcheur, les forces déclarées, la fiabilité observée (EWMA des succès/échecs), la latence moyenne et le coût. Il élargit automatiquement le pool quand un fournisseur échoue, pour survivre aux challenges anti-bot.

**Implémentation.** `outsearch/intelligence/router.py`, `outsearch/intelligence/query_intelligence.py`.

**Évaluation.** Comparer, à jeu de requêtes fixe, le Recall@10 et la latence avec et sans routage (variable `suggested`/`requested_providers`).

## 3. Evidence Diversity Optimization (clusters de sources indépendantes)

**Problème.** Compter les domaines comme « sources indépendantes » récompense la syndication : dix copies d'un même article ne valent pas dix confirmations.

**Solution.** Les résultats sont regroupés par empreinte de contenu et similarité textuelle **avec masquage des valeurs numériques** : deux articles identiques à un chiffre près restent deux clusters distincts (pour détecter la contradiction), tandis que les copies strictes sont fusionnées. Le nombre de sources indépendantes est le nombre de clusters, pas le nombre d'URLs.

**Implémentation.** `outsearch/verification/sources.py`.

**Évaluation.** Le test `test_syndicated_copies_count_as_one_independent_source` vérifie le comportement ; le test `test_contradiction_flag_on_conflicting_numbers` vérifie que les divergences numériques ne sont pas écrasées.

## 4. Freshness-Aware Ranking

**Problème.** Une recherche d'actualité et une recherche factuelle n'ont pas les mêmes besoins de fraîcheur.

**Solution.** Décroissance exponentielle paramétrable (demi-vie 365 jours), neutralité (0,5) quand la date est inconnue, et routage vers des sources d'actualité quand l'intention ou la requête l'exige.

**Implémentation.** `outsearch/ranking/source_quality.py`.

## 5. Content-Aware Extraction avec fallback

**Problème.** Aucun extracteur ne gagne sur tous les types de pages.

**Solution.** Cascade Trafilatura → readability → HTML, avec détection de pages JavaScript et rendu Playwright optionnel ; extraction PDF/JSON/Markdown ; nettoyage publicitaire ; avertissements d'injection.

**Implémentation.** `outsearch/extraction/extractor.py`, `outsearch/security/adblock.py`.

**Évaluation.** Le benchmark mesure le rappel de termes attendus sur 4 pages de types différents (résultat : 4/4 à 1,0 dans le dernier run complet).

## 6. Confidence / provenance honnête

**Problème.** Les scores de moteurs sont souvent présentés comme des probabilités de vérité.

**Solution.** Les scores sont explicitement des heuristiques de classement (poids configurables), et la vérification distingue corroboré / source unique / contradiction potentielle. Aucune probabilité n'est inventée.

**Implémentation.** `outsearch/ranking/hybrid.py`, `outsearch/verification/sources.py`.

## Ce qui n'est pas revendiqué

- Pas de LTR entraîné.
- Pas de cross-encoder embarqué.
- Pas de synthèse générative : `research` est extractif.
- Pas de crawl distribué.

Ces éléments figurent dans `ROADMAP.md` et ne sont pas présentés comme livrés.
