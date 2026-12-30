"""Private knowledge engine.

Indexes explicitly authorised local documents and Git repositories into a
separate namespace/index, never mixed with public web search. Access is limited
to configured roots (or an explicit allow-all flag for the API caller), with
size limits and extension filters.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Config
from ..errors import NotFoundError, SecurityError, ValidationError
from ..extraction.extractor import extract_html_static
from ..indexing.semantic import SemanticHit, SemanticIndex

SUPPORTED_EXTENSIONS = {
    ".md", ".markdown", ".txt", ".rst", ".html", ".htm", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".csv", ".tsv", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".java", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".sh",
    ".sql", ".xml", ".pdf",
}
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build", ".tox"}


@dataclass(slots=True)
class IndexResult:
    indexed_documents: int
    indexed_chunks: int
    skipped: list[dict[str, str]]
    errors: list[dict[str, str]]
    namespace: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "indexed_documents": self.indexed_documents,
            "indexed_chunks": self.indexed_chunks,
            "skipped": self.skipped[:50],
            "errors": self.errors[:50],
            "namespace": self.namespace,
        }


def _extract_pdf_text(path: Path, max_bytes: int) -> str:
    if path.stat().st_size > max_bytes:
        raise ValidationError(f"File too large: {path.name}")
    from ..extraction.extractor import _extract_pdf

    markdown, _, _ = _extract_pdf(path.read_bytes(), max_chars=200_000)
    return markdown


def _read_text_file(path: Path, max_bytes: int) -> str:
    if path.stat().st_size > max_bytes:
        raise ValidationError(f"File too large: {path.name}")
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf_text(path, max_bytes)
    raw = path.read_bytes()
    if suffix in {".html", ".htm"}:
        _, markdown, text, _ = extract_html_static(raw.decode("utf-8", errors="replace"), str(path))
        return text or markdown
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


class PrivateKnowledgeEngine:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.index = SemanticIndex(
            data_dir=Path(config.private.data_dir) / "index",
            dimensions=config.ranking.dense_dimensions,
            namespace="private",
            chunk_chars=config.private.max_chunk_chars,
            chunk_overlap=config.private.chunk_overlap,
        )

    def _check_path(self, path: Path, *, allow_unrestricted: bool = False) -> Path:
        resolved = path.expanduser().resolve()
        roots = [Path(r).expanduser().resolve() for r in self.config.private.allowed_roots]
        if roots:
            if not any(resolved == root or root in resolved.parents for root in roots):
                raise SecurityError(
                    f"Path is outside allowed private roots: {resolved}",
                    detail="Configure OUTSEARCH_PRIVATE_ROOTS to authorise this location.",
                )
        elif not allow_unrestricted:
            # Default safe mode: allow paths under the configured data dir or the current workspace only.
            cwd = Path.cwd().resolve()
            data_dir = Path(self.config.private.data_dir).expanduser().resolve()
            if not (resolved == data_dir or data_dir in resolved.parents or resolved == cwd or cwd in resolved.parents):
                raise SecurityError(
                    f"Path is outside the workspace: {resolved}",
                    detail="Set OUTSEARCH_PRIVATE_ROOTS to authorise additional directories.",
                )
        if not resolved.exists():
            raise NotFoundError(f"Path does not exist: {resolved}")
        return resolved

    def index_path(
        self,
        path: str | os.PathLike[str],
        *,
        recursive: bool = True,
        namespace: str = "private",
        include: list[str] | None = None,
        exclude: list[str] | None = None,
        allow_unrestricted: bool = False,
    ) -> IndexResult:
        target = self._check_path(Path(path), allow_unrestricted=allow_unrestricted)
        files: list[Path] = []
        if target.is_file():
            files = [target]
        elif target.is_dir():
            files = self._walk(target, recursive=recursive, include=include, exclude=exclude)
        else:
            raise ValidationError(f"Unsupported path type: {target}")

        max_bytes = self.config.private.max_document_bytes
        indexed_docs = 0
        indexed_chunks = 0
        skipped: list[dict[str, str]] = []
        errors: list[dict[str, str]] = []
        for file_path in files:
            suffix = file_path.suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                skipped.append({"path": str(file_path), "reason": f"unsupported extension {suffix or '(none)'}"})
                continue
            try:
                text = _read_text_file(file_path, max_bytes)
                if not text.strip():
                    skipped.append({"path": str(file_path), "reason": "empty document"})
                    continue
                doc_id = hashlib.sha1(str(file_path).encode("utf-8")).hexdigest()[:16]
                title = file_path.name
                if suffix in {".md", ".markdown"}:
                    for line in text.splitlines():
                        if line.strip().startswith("#"):
                            title = line.strip().lstrip("#").strip() or title
                            break
                chunks = self.index.add_document(
                    doc_id=doc_id,
                    title=title,
                    text=text,
                    source=str(file_path),
                    metadata={
                        "kind": "private",
                        "namespace": namespace,
                        "extension": suffix,
                        "size_bytes": file_path.stat().st_size,
                    },
                )
                indexed_docs += 1
                indexed_chunks += chunks
            except Exception as exc:
                errors.append({"path": str(file_path), "error": str(exc)[:300]})
        self.index.save()
        return IndexResult(indexed_docs, indexed_chunks, skipped, errors, namespace)

    def index_repository(
        self,
        repository: str,
        *,
        branch: str | None = None,
        namespace: str = "private",
        include: list[str] | None = None,
        exclude: list[str] | None = None,
        allow_unrestricted: bool = False,
    ) -> IndexResult:
        """Index a local Git repository working tree (or a cloned URL into data dir)."""
        repo_path = Path(repository).expanduser()
        if repo_path.exists():
            resolved = self._check_path(repo_path, allow_unrestricted=allow_unrestricted)
            if not (resolved / ".git").exists():
                # Allow a plain directory too, but report clearly.
                pass
            return self.index_path(
                resolved, recursive=True, namespace=namespace, include=include, exclude=exclude,
                allow_unrestricted=allow_unrestricted,
            )
        # Remote URL: clone shallowly into the private data directory.
        if repository.startswith(("https://", "http://", "git@", "ssh://")):
            if repository.startswith("ssh://"):
                raise SecurityError("SSH remotes are not supported in automatic cloning")
            if repository.startswith("http://"):
                raise SecurityError("Plain HTTP remotes are not allowed; use HTTPS")
            # SSRF guard: a repository URL is attacker-controlled input and must
            # not reach loopback/private/link-local/metadata addresses.
            from urllib.parse import urlsplit

            from ..security.ssrf import SSRFGuard, validate_url_syntax

            validate_url_syntax(repository)
            host = (urlsplit(repository).hostname or "").lower()
            guard = SSRFGuard(
                allow_private_networks=self.config.fetch.allow_private_networks,
                allowed_private_hosts=self.config.fetch.allowed_private_hosts,
            )
            # Resolve and validate all addresses synchronously before spawning git.
            import socket

            try:
                infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            except socket.gaierror as exc:
                raise ValidationError(f"Cannot resolve repository host {host}: {exc}") from exc
            for info in infos:
                if not guard.ip_allowed(info[4][0], host):
                    raise SecurityError(f"Repository host {host} resolves to a blocked address")
            clone_root = Path(self.config.private.data_dir) / "repos"
            clone_root.mkdir(parents=True, exist_ok=True)
            name = hashlib.sha1(repository.encode()).hexdigest()[:12]
            dest = clone_root / name
            if not dest.exists():
                cmd = ["git", "clone", "--depth", "1"]
                if branch:
                    cmd += ["--branch", branch]
                cmd += [repository, str(dest)]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                if proc.returncode != 0:
                    raise ValidationError(f"git clone failed: {proc.stderr.strip()[:400]}")
            return self.index_path(
                dest, recursive=True, namespace=namespace, include=include, exclude=exclude,
                allow_unrestricted=True,
            )
        raise NotFoundError(f"Repository not found: {repository}")

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        metadata_filter: dict[str, Any] | None = None,
        source_prefix: str | None = None,
    ) -> list[SemanticHit]:
        return self.index.search(query, limit=limit, metadata_filter=metadata_filter, source_prefix=source_prefix)

    def stats(self) -> dict[str, Any]:
        return {
            "documents": self.index.document_count,
            "chunks": self.index.chunk_count,
            "namespace": self.index.namespace,
            "index_path": str(self.index.path),
        }

    def _walk(self, root: Path, *, recursive: bool, include: list[str] | None, exclude: list[str] | None) -> list[Path]:
        files: list[Path] = []
        include = include or []
        exclude = exclude or []
        if not recursive:
            return sorted(p for p in root.iterdir() if p.is_file())
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
            for filename in sorted(filenames):
                file_path = Path(dirpath) / filename
                rel = str(file_path.relative_to(root))
                if include and not any(fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(filename, pattern) for pattern in include):
                    continue
                if exclude and any(fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(filename, pattern) for pattern in exclude):
                    continue
                files.append(file_path)
                if len(files) >= 10_000:
                    return files
        return files
