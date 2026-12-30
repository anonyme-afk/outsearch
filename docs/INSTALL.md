# Installation et déploiement

## Prérequis

- Python 3.11 ou supérieur (testé sur 3.14)
- pip
- Optionnel : Docker et Docker Compose
- Optionnel : Playwright/Chromium pour le rendu JavaScript

## Installation locale

```bash
git clone https://github.com/anonyme-afk/outsearch.git
cd outsearch
python -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -e ".[server]"
```

Vérification :

```bash
python -m pytest -q
outsearch --help
```

## Rendu JavaScript (optionnel)

```bash
pip install playwright
playwright install chromium
```

Activez ensuite `OUTSEARCH_RENDER_JS=true` ou passez `render_js=true` à `web_extract` / `web_crawl`.

## SearXNG (optionnel, recommandé pour la couverture)

```bash
docker compose up -d searxng
export OUTSEARCH_SEARX_URL=http://localhost:8080
```

L'instance doit autoriser le format JSON (`search.formats: [html, json]` dans `settings.yml`).

## Serveur MCP

### stdio

```bash
outsearch --transport stdio
```

### HTTP streamable

```bash
export OUTSEARCH_BEARER_TOKEN="change-me"
outsearch --transport streamable-http --host 127.0.0.1 --port 8765
curl http://127.0.0.1:8765/health
```

## Docker Compose

```bash
cp .env.example .env
# Éditer .env : définir OUTSEARCH_BEARER_TOKEN et SEARXNG_SECRET
docker compose up -d --build
curl http://127.0.0.1:8765/health
```

Le service écoute sur `127.0.0.1:8765` par défaut (non exposé publiquement). Pour un déploiement distant, placez un reverse proxy TLS devant et conservez l'authentification bearer.

## Claude Code

```bash
claude mcp add outsearch -- python -m outsearch.mcp.server --transport stdio
```

Ou configuration JSON :

```json
{
  "mcpServers": {
    "outsearch": {
      "command": "python",
      "args": ["-m", "outsearch.mcp.server", "--transport", "stdio"],
      "env": {
        "OUTSEARCH_PRIVATE_ROOTS": "/chemin/vers/documents"
      }
    }
  }
}
```

Pour un serveur HTTP :

```json
{
  "mcpServers": {
    "outsearch": {
      "type": "http",
      "url": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer change-me" }
    }
  }
}
```

## Vérification de bout en bout

```bash
python scripts/mcp_smoke.py
python scripts/demo.py --scenario default
python -m outsearch.benchmarks.run --limit 10
```
