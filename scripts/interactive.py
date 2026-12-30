"""Interactive terminal REPL for outsearch (no server required).

Commands:
    /search <query>     web search (Markdown output)
    /research <question> recursive sourced research
    /extract <url>      extract one URL
    /crawl <url>        bounded crawl (max 3 pages)
    /answer <question>  extractive cited answer
    /verify <query>     source verification
    /private <query>    search the private index
    /help               show this help
    /quit               exit

Usage:
    python scripts/interactive.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from outsearch.config import Config
from outsearch.engine import OutsearchEngine

HELP = __doc__ or ""


def _print_header(title: str) -> None:
    print("\n" + "─" * 70)
    print(title)
    print("─" * 70)


async def run_command(engine: OutsearchEngine, line: str) -> bool:
    command, _, argument = line.partition(" ")
    command = command.lower().strip()
    argument = argument.strip()
    if command in {"/quit", "/exit", "quit", "exit"}:
        return False
    if command in {"/help", "help", ""}:
        print(HELP)
        return True
    if not argument and command not in {"/help"}:
        print("Argument manquant. Tapez /help.")
        return True
    try:
        if command == "/search":
            result = await engine.web_search(argument, limit=5, format="markdown", max_tokens=2500)
            _print_header(f"Recherche : {argument}")
            print(result["markdown"])
        elif command == "/research":
            result = await engine.research(argument, max_subqueries=3, max_sources=5, time_budget_s=45)
            _print_header(f"Recherche approfondie : {argument}")
            print(result["synthesis"][:4000])
        elif command == "/extract":
            result = await engine.web_extract(argument, max_chars=3000, include_links=False)
            _print_header(f"Extraction : {argument}")
            print(f"method={result['method']} status={result['status_code']} title={result['title']!r}")
            print(result["markdown"][:2500])
        elif command == "/crawl":
            result = await engine.web_crawl(argument, max_pages=3, max_depth=1, discover_sitemap=True, resume=False)
            _print_header(f"Crawl : {argument}")
            print("stats:", result["stats"])
            for page in result["pages"]:
                print(f" - {page['url']} ({page['method']}, {len(page['markdown'])} chars)")
        elif command == "/answer":
            result = await engine.answer_search(argument, limit=4)
            _print_header(f"Réponse sourcée : {argument}")
            print(result["answer"])
            print("\nCitations:")
            for citation in result["citations"]:
                print(f"  [{citation['id']}] {citation['url']}")
        elif command == "/verify":
            result = await engine.verify_sources(argument, limit=6)
            _print_header(f"Vérification : {argument}")
            print("sources indépendantes:", result["independent_source_count"])
            print("corroboré:", [item["topic"] for item in result["corroborated"][:5]])
            print("non vérifié:", [item["topic"] for item in result["unverified"][:5]])
            print("contradictions:", len(result["contradictions"]))
        elif command == "/private":
            result = engine.private_search(argument, limit=5)
            _print_header(f"Index privé : {argument}")
            for hit in result["results"]:
                print(f" - {hit['score']:.3f} {hit['source']} :: {hit['text'][:160]}")
        else:
            print(f"Commande inconnue : {command}. Tapez /help.")
    except Exception as exc:
        print(f"Erreur : {type(exc).__name__}: {exc}")
    return True


async def main() -> int:
    engine = OutsearchEngine(Config.load())
    print("outsearch — mode interactif. Tapez /help, puis /quit pour quitter.")
    try:
        while True:
            try:
                line = await asyncio.to_thread(input, "\noutsearch> ")
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line.strip():
                continue
            if not await run_command(engine, line.strip()):
                break
    finally:
        await engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
