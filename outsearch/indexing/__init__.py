"""Local semantic index: chunking, hybrid lexical/vector retrieval, persistence."""

from .semantic import SemanticHit, SemanticIndex, chunk_text

__all__ = ["SemanticIndex", "SemanticHit", "chunk_text"]
