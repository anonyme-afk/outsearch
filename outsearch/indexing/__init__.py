"""Local semantic index: chunking, hybrid lexical/vector retrieval, persistence."""

from .semantic import SemanticIndex, SemanticHit, chunk_text

__all__ = ["SemanticIndex", "SemanticHit", "chunk_text"]
