"""Local semantic search index with hybrid lexical + vector scoring.

The default embedder is a deterministic hashing vectoriser (see
:mod:`outsearch.ranking.dense`) so the engine is fully offline and reproducible.
A BGE-M3 / sentence-transformers backend can be plugged in when installed; the
index stores vectors as plain JSON so no vector database is mandatory.

Qdrant is supported as an optional backend when ``qdrant-client`` and a running
Qdrant instance are available; the local JSON index is the default.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..ranking.bm25 import bm25_scores  # noqa: F401
from ..ranking.dense import cosine_similarity, embed_text
from ..ranking.fusion import minmax
from ..rust_accel import bm25_scores as _accel_bm25
from ..rust_accel import chunk_text as _accel_chunk


def chunk_text(text: str, *, max_chars: int = 1800, overlap: int = 200) -> list[str]:
    """Split text on paragraph/sentence boundaries with overlap.

    Uses the optional Rust chunker when the extension is installed, with the
    pure-Python implementation as a transparent fallback.
    """
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    if _accel_chunk is not None:
        try:
            return _accel_chunk(text, max_chars=max_chars, overlap=overlap)
        except Exception:
            pass
    chunks: list[str] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + max_chars)
        if end < length:
            window = text[start:end]
            boundary = max(window.rfind(". "), window.rfind("\n"), window.rfind("! "), window.rfind("? "))
            if boundary > max_chars * 0.55:
                end = start + boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks


@dataclass(slots=True)
class SemanticHit:
    id: str
    score: float
    lexical: float
    vector: float
    text: str
    source: str
    title: str = ""
    url: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "score": round(self.score, 4),
            "lexical": round(self.lexical, 4),
            "vector": round(self.vector, 4),
            "text": self.text,
            "source": self.source,
            "title": self.title,
            "url": self.url,
            "metadata": self.metadata,
        }


class SemanticIndex:
    def __init__(
        self,
        *,
        data_dir: str | os.PathLike[str] = ".outsearch_index",
        dimensions: int = 512,
        namespace: str = "default",
        chunk_chars: int = 1800,
        chunk_overlap: int = 200,
        backend: str = "local",
        qdrant_url: str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.dimensions = dimensions
        self.namespace = namespace
        self.chunk_chars = chunk_chars
        self.chunk_overlap = chunk_overlap
        self.backend = backend
        self.qdrant_url = qdrant_url or os.environ.get("QDRANT_URL")
        self._records: list[dict[str, Any]] = []
        self._dirty = False
        self._load()

    @property
    def path(self) -> Path:
        return self.data_dir / f"index_{self.namespace}.json"

    def _load(self) -> None:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._records = list(data.get("records", []))
            except Exception:
                self._records = []

    def save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"namespace": self.namespace, "dimensions": self.dimensions, "records": self._records}, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(self.path)
        self._dirty = False

    # ---- indexing -------------------------------------------------------
    def add_document(
        self,
        *,
        doc_id: str,
        title: str,
        text: str,
        source: str = "",
        url: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Index a document, replacing any previous chunks with the same doc_id."""
        self._records = [r for r in self._records if r.get("doc_id") != doc_id]
        chunks = chunk_text(text, max_chars=self.chunk_chars, overlap=self.chunk_overlap)
        count = 0
        for index, chunk in enumerate(chunks):
            vector = embed_text(f"{title}\n{chunk}", self.dimensions)
            self._records.append(
                {
                    "id": f"{doc_id}:{index}",
                    "doc_id": doc_id,
                    "chunk_index": index,
                    "title": title,
                    "text": chunk,
                    "source": source,
                    "url": url or source,
                    "metadata": metadata or {},
                    "vector": [round(v, 6) for v in vector],
                }
            )
            count += 1
        self._dirty = True
        return count

    def delete_document(self, doc_id: str) -> int:
        before = len(self._records)
        self._records = [r for r in self._records if r.get("doc_id") != doc_id]
        self._dirty = True
        return before - len(self._records)

    def clear(self) -> None:
        self._records.clear()
        self._dirty = True

    @property
    def document_count(self) -> int:
        return len({r.get("doc_id") for r in self._records})

    @property
    def chunk_count(self) -> int:
        return len(self._records)

    # ---- search ---------------------------------------------------------
    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        metadata_filter: dict[str, Any] | None = None,
        source_prefix: str | None = None,
        lexical_weight: float = 0.45,
        vector_weight: float = 0.55,
    ) -> list[SemanticHit]:
        if not self._records or not query.strip():
            return []
        candidates = self._records
        if metadata_filter:
            candidates = [
                r for r in candidates
                if all(r.get("metadata", {}).get(k) == v for k, v in metadata_filter.items())
            ]
        if source_prefix:
            candidates = [r for r in candidates if str(r.get("source", "")).startswith(source_prefix)]
        if not candidates:
            return []
        docs = [f"{r['title']}\n{r['text']}" for r in candidates]
        lex = _accel_bm25(query, docs)
        lex_n = minmax(lex)
        qvec = embed_text(query, self.dimensions)
        vecs = [cosine_similarity(qvec, r["vector"]) for r in candidates]
        vec_n = minmax([max(0.0, v) for v in vecs])
        hits: list[SemanticHit] = []
        for idx, record in enumerate(candidates):
            score = lexical_weight * lex_n[idx] + vector_weight * vec_n[idx]
            hits.append(
                SemanticHit(
                    id=record["id"],
                    score=score,
                    lexical=lex[idx],
                    vector=vecs[idx],
                    text=record["text"],
                    source=record.get("source", ""),
                    title=record.get("title", ""),
                    url=record.get("url", ""),
                    metadata=dict(record.get("metadata", {})),
                )
            )
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]
