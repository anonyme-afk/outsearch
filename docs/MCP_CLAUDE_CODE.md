# Guide de connexion à Claude Code et autres clients MCP

## Claude Code (CLI)

Ajout rapide :

```bash
claude mcp add outsearch -- python -m outsearch.mcp.server --transport stdio
```

Lister :

```bash
claude mcp list
```

Dans une session Claude Code, demandez par exemple :

```
Cherche avec outsearch les informations récentes sur le Model Context Protocol
et cite les sources.
```

## Claude Desktop

Fichier de configuration (`claude_desktop_config.json`) :

```json
{
  "mcpServers": {
    "outsearch": {
      "command": "python",
      "args": ["-m", "outsearch.mcp.server", "--transport", "stdio"],
      "env": {}
    }
  }
}
```

## Clients HTTP MCP

URL : `http://<hôte>:8765/mcp`
En-tête : `Authorization: Bearer <OUTSEARCH_BEARER_TOKEN>`

Le transport respecte la spécification MCP 2025-11-25 : JSON-RPC 2.0, `initialize`, `tools/list`, `tools/call`, `inputSchema`, `structuredContent`, `isError`, annulation via `notifications/cancelled`.

## Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| Aucun outil découvert | Serveur non démarré ou mauvais chemin Python | Tester `python -m outsearch.mcp.server --transport stdio` manuellement |
| `401 unauthorized` | Jeton bearer absent ou différent | Vérifier `OUTSEARCH_BEARER_TOKEN` et l'en-tête |
| Recherche vide | Challenges anti-bot ou réseau bloqué | Configurer SearXNG (`OUTSEARCH_SEARX_URL`) |
| `unsafe_url` | SSRF bloqué volontairement | Utiliser une URL publique, ou autoriser explicitement un hôte privé |
| Extraction vide | Page JavaScript | Activer `render_js=true` ou `OUTSEARCH_RENDER_JS=true` |
| Rendu JS indisponible | Playwright non installé | `pip install playwright && playwright install chromium` |
