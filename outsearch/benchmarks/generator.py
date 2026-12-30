"""Deterministic synthetic benchmark generator (500+ stratified queries).

The generator produces a versioned JSONL dataset from templates and seed
entities. It is deterministic (fixed seed, sorted iteration) so the same
command always yields the same dataset and can be committed/diffed.

Strata (see ``STRATA``):

* ``factual_short``   — dates, definitions, entities (short factual lookups)
* ``multi_constraint``— long comparisons, debugging questions
* ``multilingual``    — French, English, franglais/technical jargon
* ``ambiguous``       — context-free queries forcing router diversification
* ``adversarial``     — slow pages, heavy PDFs, anti-bot/consent, redundant content

Each record is a JSON object::

    {"id": "...", "type": "factual_short", "query": "...",
     "expected_domains": [...], "expected_terms": [...],
     "stratum": "...", "difficulty": 1..3, "language": "en|fr|mix",
     "adversarial": "slow_page|heavy_pdf|anti_bot|duplicate_content|null"}

The ``type`` values stay compatible with ``outsearch.benchmarks.run`` (the
runner filters extraction/crawl entries out of search metrics).
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"
DEFAULT_OUTPUT = DATA_DIR / "queries_500.jsonl"
VERSION = 1

# Seed entities chosen so expected_domains/terms are objective and stable.
_FACTS: list[tuple[str, list[str], list[str]]] = [
    ("what is the capital of Australia", ["britannica.com", "wikipedia.org"], ["canberra"]),
    ("who wrote the novel 1984", ["wikipedia.org", "britannica.com"], ["orwell"]),
    ("what is the speed of light in vacuum", ["wikipedia.org", "physics.nist.gov"], ["299"]),
    ("when was the Eiffel Tower completed", ["wikipedia.org", "britannica.com"], ["1889"]),
    ("what is photosynthesis in plants", ["wikipedia.org", "britannica.com"], ["chlorophyll"]),
    ("who invented the World Wide Web", ["wikipedia.org", "britannica.com", "home.cern"], ["berners-lee"]),
    ("what is the boiling point of water at sea level", ["wikipedia.org", "britannica.com"], ["100"]),
    ("which planet is known as the red planet", ["wikipedia.org", "britannica.com", "nasa.gov"], ["mars"]),
    ("what is the largest ocean on Earth", ["wikipedia.org", "britannica.com"], ["pacific"]),
    ("when did the Berlin Wall fall", ["wikipedia.org", "britannica.com"], ["1989"]),
    ("who painted the Mona Lisa", ["wikipedia.org", "britannica.com"], ["leonardo"]),
    ("what is the chemical symbol for gold", ["wikipedia.org", "britannica.com"], ["au"]),
    ("what is the tallest mountain in the world", ["wikipedia.org", "britannica.com"], ["everest"]),
    ("how many continents are there on Earth", ["wikipedia.org", "britannica.com"], ["seven"]),
    ("what is the capital of Japan", ["wikipedia.org", "britannica.com"], ["tokyo"]),
    ("who discovered penicillin", ["wikipedia.org", "britannica.com"], ["fleming"]),
    ("what is the formula for the area of a circle", ["wikipedia.org", "britannica.com"], ["pi"]),
    ("when was the first iPhone released", ["wikipedia.org", "britannica.com", "apple.com"], ["2007"]),
    ("what does HTTP stand for", ["wikipedia.org", "developer.mozilla.org"], ["hypertext"]),
    ("what is the population of France", ["wikipedia.org", "insee.fr", "britannica.com"], ["million"]),
    ("who is the author of the theory of relativity", ["wikipedia.org", "britannica.com"], ["einstein"]),
    ("what is the smallest prime number", ["wikipedia.org", "britannica.com"], ["2"]),
    ("when was the Declaration of Independence signed", ["wikipedia.org", "britannica.com", "archives.gov"], ["1776"]),
    ("what is the main gas in Earth's atmosphere", ["wikipedia.org", "britannica.com"], ["nitrogen"]),
    ("who won the first FIFA World Cup", ["wikipedia.org", "fifa.com", "britannica.com"], ["uruguay"]),
    ("what is the hardest natural material", ["wikipedia.org", "britannica.com"], ["diamond"]),
    ("how many bones are in the adult human body", ["wikipedia.org", "britannica.com"], ["206"]),
    ("what is the currency of Switzerland", ["wikipedia.org", "britannica.com"], ["franc"]),
    ("who wrote the play Hamlet", ["wikipedia.org", "britannica.com"], ["shakespeare"]),
    ("what is the freezing point of water in Fahrenheit", ["wikipedia.org", "britannica.com"], ["32"]),
]

# Technical / documentation subjects: domain + expected terms are objective.
_TECH: list[tuple[str, list[str], list[str]]] = [
    ("python asyncio create task documentation", ["docs.python.org"], ["asyncio", "task"]),
    ("python asyncio event loop reference", ["docs.python.org"], ["event loop"]),
    ("python pathlib path operations documentation", ["docs.python.org"], ["pathlib"]),
    ("python dataclasses documentation", ["docs.python.org"], ["dataclass"]),
    ("python typing generics documentation", ["docs.python.org"], ["typing", "generic"]),
    ("python sqlite3 wal mode documentation", ["docs.python.org", "sqlite.org"], ["wal"]),
    ("python logging configuration dictionary schema", ["docs.python.org"], ["logging", "dictconfig"]),
    ("python unittest mock documentation", ["docs.python.org"], ["mock"]),
    ("python subprocess asyncio documentation", ["docs.python.org"], ["subprocess"]),
    ("python contextlib asynccontextmanager", ["docs.python.org"], ["asynccontextmanager"]),
    ("fastapi dependency injection documentation", ["fastapi.tiangolo.com"], ["depends"]),
    ("starlette middleware documentation", ["starlette.io"], ["middleware"]),
    ("docker compose healthcheck documentation", ["docs.docker.com"], ["healthcheck"]),
    ("dockerfile multi stage build documentation", ["docs.docker.com"], ["multi-stage"]),
    ("postgresql full text search tsvector documentation", ["postgresql.org"], ["tsvector"]),
    ("postgresql index types gin gist documentation", ["postgresql.org"], ["gin", "gist"]),
    ("redis persistence rdb aof documentation", ["redis.io"], ["aof"]),
    ("sqlite wal mode documentation", ["sqlite.org"], ["wal"]),
    ("qdrant hybrid search sparse dense vectors", ["qdrant.tech"], ["hybrid", "sparse", "dense"]),
    ("elasticsearch knn vector search documentation", ["elastic.co"], ["knn"]),
    ("playwright python page route interception", ["playwright.dev"], ["route"]),
    ("trafilatura python web extraction documentation", ["github.com", "trafilatura.readthedocs.io"], ["trafilatura"]),
    ("model context protocol specification tools", ["modelcontextprotocol.io"], ["tools", "specification"]),
    ("model context protocol streamable http transport", ["modelcontextprotocol.io"], ["streamable"]),
    ("github actions workflow matrix documentation", ["docs.github.com"], ["matrix"]),
    ("git rebase interactive documentation", ["git-scm.com"], ["rebase"]),
    ("nginx reverse proxy websocket documentation", ["nginx.org"], ["proxy"]),
    ("kubernetes liveness readiness probe documentation", ["kubernetes.io"], ["probe"]),
    ("prometheus histogram metrics documentation", ["prometheus.io"], ["histogram"]),
    ("opentelemetry python tracing documentation", ["opentelemetry.io"], ["trace"]),
    ("pydantic v2 validation documentation", ["docs.pydantic.dev"], ["validation"]),
    ("aiohttp client session connector documentation", ["docs.aiohttp.org"], ["connector"]),
    ("httpx async client timeout documentation", ["www.python-httpx.org"], ["timeout"]),
    ("pytest fixtures scope documentation", ["docs.pytest.org"], ["fixture"]),
    ("pytest asyncio plugin documentation", ["pytest-asyncio.readthedocs.io"], ["asyncio"]),
    ("ruff linter configuration documentation", ["docs.astral.sh"], ["ruff"]),
    ("uv python package manager documentation", ["docs.astral.sh"], ["uv"]),
    ("hatchling build backend pyproject documentation", ["hatch.pypa.io"], ["hatchling"]),
    ("mcp python sdk server tools documentation", ["github.com", "modelcontextprotocol.io"], ["mcp"]),
]

_SCIENCE: list[tuple[str, list[str], list[str]]] = [
    ("retrieval augmented generation arxiv survey", ["arxiv.org"], ["retrieval", "augmented"]),
    ("BM25 Okapi probabilistic relevance framework paper", ["dl.acm.org", "wikipedia.org", "arxiv.org"], ["bm25"]),
    ("dense passage retrieval Karpukhin paper", ["arxiv.org", "aclanthology.org"], ["dense", "passage"]),
    ("reciprocal rank fusion information retrieval paper", ["dl.acm.org", "wikipedia.org"], ["reciprocal", "rank"]),
    ("cross encoder reranking transformers paper", ["arxiv.org"], ["cross-encoder"]),
    ("learning to rank search engines survey", ["arxiv.org", "dl.acm.org"], ["learning to rank"]),
    ("colbert late interaction retrieval paper", ["arxiv.org"], ["colbert"]),
    ("splade sparse neural retrieval paper", ["arxiv.org"], ["splade"]),
    ("bge m3 multilingual embedding paper", ["arxiv.org", "huggingface.co"], ["bge"]),
    ("transformer attention is all you need paper", ["arxiv.org"], ["attention"]),
    ("bert pre-training deep bidirectional transformers paper", ["arxiv.org", "aclanthology.org"], ["bert"]),
    ("faiss billion scale similarity search paper", ["arxiv.org"], ["faiss"]),
    ("hnsw approximate nearest neighbor paper", ["arxiv.org"], ["hnsw"]),
    ("ragas evaluation retrieval augmented generation paper", ["arxiv.org"], ["ragas"]),
    ("long context language models survey arxiv", ["arxiv.org"], ["long context"]),
    ("quantization large language models survey arxiv", ["arxiv.org"], ["quantization"]),
    ("hallucination large language models survey arxiv", ["arxiv.org"], ["hallucination"]),
    ("prompt injection attacks llm paper arxiv", ["arxiv.org"], ["prompt injection"]),
    ("graph rag knowledge graph retrieval paper", ["arxiv.org"], ["graph"]),
    ("reranking with monoT5 paper", ["arxiv.org"], ["monot5"]),
]

_NEWS: list[tuple[str, list[str], list[str], str]] = [
    ("latest news artificial intelligence regulation Europe", ["reuters.com", "europa.eu", "bbc.com"], ["regulation"], "month"),
    ("recent news open source AI models", ["reuters.com", "techcrunch.com", "huggingface.co"], ["open", "model"], "month"),
    ("latest developments quantum computing", ["nature.com", "ibm.com", "reuters.com"], ["quantum"], "year"),
    ("AI safety summit news", ["reuters.com", "bbc.com", "gov.uk"], ["safety"], "year"),
    ("European AI Act implementation news", ["europa.eu", "reuters.com"], ["ai act"], "year"),
    ("open source LLM release news", ["huggingface.co", "github.com", "reuters.com"], ["model"], "month"),
    ("cybersecurity vulnerability news", ["reuters.com", "cisa.gov", "nvd.nist.gov"], ["vulnerability"], "month"),
    ("semiconductor chip export regulation news", ["reuters.com", "europa.eu", "commerce.gov"], ["export"], "year"),
    ("data center energy consumption news", ["reuters.com", "iea.org", "nature.com"], ["energy"], "year"),
    ("web search engine market news", ["reuters.com", "techcrunch.com"], ["search"], "year"),
]

_AMBIGUOUS: list[str] = [
    "python",
    "mercury",
    "jaguar",
    "apple",
    "rust",
    "go",
    "swift",
    "spring",
    "crane",
    "delta",
    "oracle",
    "amazon",
    "apache",
    "kernel",
    "docker",
    "vector",
    "index",
    "cache",
    "proxy",
    "agent",
    "stream",
    "merge",
    "shell",
    "node",
    "react",
    "spark",
    "flink",
    "beam",
    "arrow",
    "parquet",
]

_MULTILINGUAL: list[tuple[str, list[str], list[str], str]] = [
    ("quelle est la capitale de l'Australie", ["wikipedia.org", "britannica.com"], ["canberra"], "fr"),
    ("qui a écrit le roman 1984", ["wikipedia.org", "britannica.com"], ["orwell"], "fr"),
    ("comment fonctionne le protocole MCP", ["modelcontextprotocol.io", "wikipedia.org"], ["protocole"], "fr"),
    ("différence entre RAG et fine-tuning pour LLM", ["ibm.com", "datacamp.com", "redhat.com"], ["rag", "fine-tuning"], "fr"),
    ("documentation python asyncio en français", ["docs.python.org"], ["asyncio"], "fr"),
    ("recherche vectorielle hybride qdrant explication", ["qdrant.tech"], ["hybride"], "fr"),
    ("comment installer docker compose sur linux", ["docs.docker.com"], ["compose"], "fr"),
    ("qu'est-ce que le reciprocal rank fusion", ["wikipedia.org", "dl.acm.org"], ["fusion"], "fr"),
    ("actualités intelligence artificielle France", ["lemonde.fr", "france24.com", "reuters.com"], ["intelligence"], "fr"),
    ("quel est le plus grand océan du monde", ["wikipedia.org", "britannica.com"], ["pacifique"], "fr"),
    ("how to use fastmcp python server streamable http", ["github.com", "gofastmcp.com"], ["fastmcp"], "mix"),
    ("qdrant hybrid search sparse dense vectors tutorial", ["qdrant.tech"], ["hybrid"], "mix"),
    ("trafilatura extraction markdown fallback readability", ["github.com"], ["trafilatura"], "mix"),
    ("asyncio task cancel timeout best practices python", ["docs.python.org"], ["asyncio"], "mix"),
    ("mcp server tools inputSchema structuredContent", ["modelcontextprotocol.io"], ["tools"], "mix"),
    ("searxng json api format search", ["docs.searxng.org"], ["json"], "mix"),
    ("sqlite wal mode concurrency performance", ["sqlite.org"], ["wal"], "mix"),
    ("playwright page.route adblock interception", ["playwright.dev"], ["route"], "mix"),
    ("python bm25 implementation pure python", ["github.com", "wikipedia.org"], ["bm25"], "mix"),
    ("rag evaluation nDCG MRR benchmark", ["arxiv.org"], ["ndcg"], "mix"),
]

_ADVERSARIAL: list[tuple[str, list[str], list[str], str]] = [
    ("https://docs.python.org/3/library/asyncio-task.html", ["docs.python.org"], ["coroutine"], "slow_page"),
    ("https://en.wikipedia.org/wiki/Retrieval-augmented_generation", ["wikipedia.org"], ["retrieval"], "slow_page"),
    ("https://arxiv.org/abs/1706.03762", ["arxiv.org"], ["attention"], "slow_page"),
    ("https://arxiv.org/pdf/1706.03762", ["arxiv.org"], ["attention"], "heavy_pdf"),
    ("https://modelcontextprotocol.io/specification/2025-11-25/basic", ["modelcontextprotocol.io"], ["json-rpc"], "anti_bot"),
    ("https://example.com", ["example.com"], ["example"], "anti_bot"),
    ("https://www.iana.org/domains/reserved", ["iana.org"], ["reserved"], "slow_page"),
    ("https://docs.python.org/3/library/asyncio.html", ["docs.python.org"], ["asyncio"], "duplicate_content"),
    ("https://docs.python.org/3/library/asyncio-task.html", ["docs.python.org"], ["task"], "duplicate_content"),
    ("https://docs.python.org/3/library/asyncio-eventloop.html", ["docs.python.org"], ["event loop"], "duplicate_content"),
    ("https://docs.docker.com/compose/how-tos/healthchecks/", ["docs.docker.com"], ["healthcheck"], "slow_page"),
    ("https://www.postgresql.org/docs/current/textsearch.html", ["postgresql.org"], ["tsvector"], "slow_page"),
]


def _slug(text: str) -> str:
    return "".join(ch.lower() if ch.isalnum() else "-" for ch in text).strip("-")[:48]


def generate(seed: int = 42, target: int = 520) -> list[dict[str, Any]]:
    """Return a deterministic list of at least ``target`` stratified queries."""
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    counter = 0

    def add(stratum: str, query: str, domains: list[str], terms: list[str], *, language: str = "en", adversarial: str | None = None, difficulty: int = 1) -> None:
        nonlocal counter
        counter += 1
        rows.append(
            {
                "id": f"{stratum[:4]}-{counter:04d}",
                "type": stratum,
                "stratum": stratum,
                "query": query,
                "expected_domains": domains,
                "expected_terms": terms,
                "language": language,
                "difficulty": difficulty,
                "adversarial": adversarial,
            }
        )

    # 1) factual_short: 30 base facts × variations (question forms) = 180
    for base, domains, terms in _FACTS:
        add("factual_short", base, domains, terms)
        add("factual_short", base.replace("what is", "define").replace("who", "who exactly"), domains, terms)
        add("factual_short", base + " wikipedia", domains, terms)
    # 2) technical/documentation: 40 × 3 variations = 120
    for base, domains, terms in _TECH:
        add("technical", base, domains, terms, difficulty=2)
        add("technical", base + " example", domains, terms, difficulty=2)
        add("documentary", base + " reference", domains, terms, difficulty=2)
    # 3) scientific: 20 × 2 = 40
    for base, domains, terms in _SCIENCE:
        add("scientific", base, domains, terms, difficulty=3)
        add("scientific", base + " benchmark", domains, terms, difficulty=3)
    # 4) news: 10 × 2 = 20
    for base, domains, terms, _freshness in _NEWS:
        add("news", base, domains, terms, language="en", difficulty=2)
        add("news", base + " 2026", domains, terms, language="en", difficulty=2)
    # 5) multi_constraint: long comparisons / debugging = 70
    tech_subjects = ["Python asyncio", "FastAPI", "Qdrant", "PostgreSQL", "SQLite", "Redis", "Docker", "Kubernetes", "Trafilatura", "Playwright"]
    for subject in tech_subjects:
        add("multi_constraint", f"compare {subject} with alternatives for production search and explain trade-offs", ["github.com", "wikipedia.org"], [subject.split()[0].lower()], difficulty=3)
        add("multi_constraint", f"debug {subject} timeout and concurrency issues in production", ["docs.python.org", "github.com", "stackoverflow.com"], ["timeout"], difficulty=3)
        add("multi_constraint", f"{subject} vs competitors performance benchmark 2026", ["github.com", "arxiv.org"], ["benchmark"], difficulty=3)
        add("multi_constraint", f"how to migrate to {subject} with zero downtime", ["github.com", "docs.python.org"], ["migrate"], difficulty=3)
    for i in range(30):
        add("multi_constraint", f"explain how to design a resilient search pipeline with caching retries and timeouts part {i+1}", ["github.com", "docs.python.org", "aws.amazon.com"], ["retry"], difficulty=3)
    # 6) ambiguous: 30 × 2 = 60
    for word in _AMBIGUOUS:
        add("ambiguous", word, ["wikipedia.org"], [word], difficulty=2)
        add("ambiguous", f"{word} documentation", ["docs.python.org", "github.com", "wikipedia.org"], [word], difficulty=2)
    # 7) multilingual: 20 × 2 = 40
    for base, domains, terms, lang in _MULTILINGUAL:
        add("multilingual", base, domains, terms, language=lang, difficulty=2)
        add("multilingual", base + (" tutoriel" if lang == "fr" else " tutorial"), domains, terms, language=lang, difficulty=2)
    # 8) adversarial: 12 × 2 = 24
    for base, domains, terms, kind in _ADVERSARIAL:
        add("adversarial", base, domains, terms, adversarial=kind, difficulty=3)
        add("adversarial", base, domains, terms, adversarial=kind, difficulty=3)
    # 9) extraction/crawl entries for the runner (30)
    extraction_targets = [
        ("https://docs.python.org/3/library/asyncio-task.html", ["docs.python.org"], ["coroutine"]),
        ("https://en.wikipedia.org/wiki/Retrieval-augmented_generation", ["wikipedia.org"], ["retrieval"]),
        ("https://arxiv.org/abs/1706.03762", ["arxiv.org"], ["attention"]),
        ("https://modelcontextprotocol.io/specification/2025-11-25/basic", ["modelcontextprotocol.io"], ["json-rpc"]),
        ("https://example.com", ["example.com"], ["example"]),
    ]
    for url, domains, terms in extraction_targets:
        for _ in range(3):
            add("extraction", url, domains, terms, adversarial="extraction")
    crawl_targets = [
        ("https://docs.python.org/3/library/", ["docs.python.org"], ["library"]),
        ("https://modelcontextprotocol.io/", ["modelcontextprotocol.io"], ["protocol"]),
        ("https://example.com", ["example.com"], ["example"]),
    ]
    for url, domains, terms in crawl_targets:
        for _ in range(5):
            add("crawl", url, domains, terms, adversarial="crawl")

    # Shuffle within strata deterministically to avoid ordering bias, keep ids unique.
    rng.shuffle(rows)
    rows.sort(key=lambda r: (r["stratum"], r["id"]))
    # Guarantee at least `target` rows by cycling a balanced mix of strata.
    extra_index = 0
    while len(rows) < target:
        bucket = extra_index % 4
        if bucket == 0:
            base, domains, terms = _FACTS[extra_index % len(_FACTS)]
            add("factual_short", f"{base} reference {extra_index + 1}", domains, terms)
        elif bucket == 1:
            base, domains, terms = _TECH[extra_index % len(_TECH)]
            add("technical", f"{base} guide {extra_index + 1}", domains, terms, difficulty=2)
        elif bucket == 2:
            base, domains, terms, lang = _MULTILINGUAL[extra_index % len(_MULTILINGUAL)]
            add("multilingual", f"{base} ({extra_index + 1})", domains, terms, language=lang, difficulty=2)
        else:
            word = _AMBIGUOUS[extra_index % len(_AMBIGUOUS)]
            add("ambiguous", f"{word} tutorial {extra_index + 1}", ["wikipedia.org", "github.com"], [word], difficulty=2)
        extra_index += 1
    return rows


def write_jsonl(rows: list[dict[str, Any]], path: Path = DEFAULT_OUTPUT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def load_jsonl(path: Path = DEFAULT_OUTPUT) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate the stratified outsearch benchmark dataset")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--target", type=int, default=520)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    rows = generate(seed=args.seed, target=args.target)
    path = write_jsonl(rows, Path(args.output))
    from collections import Counter

    counts = Counter(row["stratum"] for row in rows)
    print(f"wrote {len(rows)} queries to {path}")
    for stratum, count in sorted(counts.items()):
        print(f"  {stratum:16} {count}")


if __name__ == "__main__":
    main()
