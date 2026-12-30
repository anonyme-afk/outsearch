# SECURITY.md

## Modèle de menace

outsearch traite du contenu web non fiable, effectue des requêtes réseau vers des URLs fournies par des utilisateurs ou des modèles, et peut être déployé à distance. Les risques principaux :

1. SSRF (accès à des réseaux internes, métadonnées cloud).
2. Redirections malveillantes.
3. Contenu web contenant des instructions destinées à l'agent (prompt injection).
4. Déni de service (pages énormes, crawls infinis, archives).
5. Fuite de données privées.
6. Accès non authentifié à un serveur distant.

## Contrôles implémentés

### SSRF

- Validation syntaxique stricte (http/https uniquement, pas d'identifiants intégrés, pas de caractères de contrôle).
- Résolution DNS puis classification des adresses : RFC1918, loopback, link-local, CGNAT, multicast, réservé, IPv4-mapped IPv6, métadonnées cloud.
- `SafeResolver` : filtrage au moment de la connexion, ce qui limite le DNS rebinding.
- Redirections validées saut par saut, avec limite de sauts.
- Hôtes privés autorisés uniquement via `OUTSEARCH_ALLOWED_PRIVATE_HOSTS` ou `OUTSEARCH_ALLOW_PRIVATE_NETWORKS=true` (à éviter en production).

### Extraction et ressources

- Limite d'octets par réponse (`OUTSEARCH_FETCH_MAX_BYTES`).
- Timeouts par requête et deadline globale.
- PDF : limite de pages et de taille.
- Crawl : `max_pages`, `max_depth`, patterns, délais, concurrence bornée.
- Playwright : contexte isolé, ressources lourdes bloquées, validation des URLs de requête, timeout.

### Filtrage publicitaire

- `block_ads=true` par défaut : listes EasyList/EasyPrivacy (téléchargées et mises en cache localement, jeu de règles de base intégré en secours), filtrage réseau dans Playwright via `page.route`, nettoyage HTML des nœuds publicitaires.
- Le filtre est appliqué avant le téléchargement des ressources ; les images, médias et polices sont également bloqués par défaut dans le navigateur.
- Fallback automatique : si la page semble bloquée/vide/anti-adblock, une seule nouvelle tentative est faite sans filtre ; si l'accès reste refusé, l'URL est abandonnée proprement.
- Moteur Python sans dépendance ; la bibliothèque optionnelle `adblock` (Rust) est utilisée automatiquement si installée.

### Contenu non fiable

- Le contenu récupéré est **toujours** traité comme une donnée, jamais comme une instruction.
- Détection heuristique de prompt injection (`outsearch/security/injection.py`) : avertissements exposés dans les métadonnées, sans exécution.
- Avertissement explicite dans chaque sortie MCP.

### Données privées

- Index séparé, jamais retourné par les outils publics.
- Racines autorisées explicites.
- Filtrage des extensions, taille maximale, exclusion `.git`, `node_modules`, environnements virtuels.

### Authentification distante

- Transport HTTP streamable : jeton bearer obligatoire si `OUTSEARCH_BEARER_TOKEN` est défini (comparaison à temps constant).
- API REST `/v1/*` : même jeton bearer requis ; `/health` reste public.
- Clones Git distants : HTTPS uniquement, validation SSRF (refus des adresses privées et des métadonnées cloud).
- En production : terminer TLS devant le serveur (reverse proxy), ne jamais exposer sans jeton.

### Secrets

- Aucune clé API requise.
- Les clés optionnelles sont lues dans l'environnement, jamais journalisées.
- `.env` exclu de Git.

## Recommandations de déploiement

1. Toujours définir `OUTSEARCH_BEARER_TOKEN` pour un serveur distant.
2. Placer le service derrière un reverse proxy TLS.
3. Ne pas activer `OUTSEARCH_ALLOW_PRIVATE_NETWORKS`.
4. Restreindre `OUTSEARCH_PRIVATE_ROOTS` au strict nécessaire.
5. Exécuter en utilisateur non privilégié (l'image Docker le fait).
6. Surveiller les journaux et les limites de débit.

## Hors périmètre v1

- Isolation par sandbox noyau (seccomp/gVisor).
- Chiffrement au repos de l'index privé.
- Audit cryptographique de la provenance.
- Protection complète contre les injections de prompt (la détection est heuristique).
