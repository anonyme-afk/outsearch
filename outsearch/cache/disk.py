"""Persistent SQLite (WAL) cache for extracted pages and search payloads.

The disk cache complements the in-memory TTL cache:

* **N1 (RAM)** — :class:`outsearch.cache.store.TTLCache` for whole search
  responses and identical provider queries.
* **N2 (disk)** — this module: extracted pages keyed by canonical URL, with the
  HTTP ``ETag`` / ``Last-Modified`` validators kept for conditional refreshes.
  Re-serving a page from disk costs a few milliseconds instead of a full fetch.

Stale-while-revalidate is implemented by :class:`outsearch.extraction.extractor.Extractor`:
a slightly stale entry is returned immediately and a background refresh is
scheduled. The cache itself only stores fresh/stale metadata.

SQLite is opened in WAL mode with a short busy timeout so concurrent readers do
not block writers. All calls run in a worker thread (``asyncio.to_thread``) so
the event loop is never blocked by disk I/O.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class PageCacheEntry:
    url: str
    page: dict[str, Any]
    stored_at: float
    etag: str | None
    last_modified: str | None

    def age_s(self) -> float:
        return max(0.0, time.time() - self.stored_at)

    def is_fresh(self, ttl_s: float) -> bool:
        return self.age_s() <= ttl_s

    def is_usable(self, stale_ttl_s: float) -> bool:
        return self.age_s() <= stale_ttl_s


_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    url TEXT PRIMARY KEY,
    page_json TEXT NOT NULL,
    stored_at REAL NOT NULL,
    etag TEXT,
    last_modified TEXT
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    stored_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pages_stored_at ON pages(stored_at);
CREATE INDEX IF NOT EXISTS idx_kv_expires_at ON kv(expires_at);
"""


class DiskCache:
    """SQLite-backed page/kv cache. Safe to share across async tasks."""

    def __init__(self, path: str | Path = ".outsearch_cache/pages.sqlite3") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = sqlite3.connect(self.path, timeout=5.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute("PRAGMA temp_store=MEMORY")
            self._conn = conn
        return self._conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            conn.executescript(_SCHEMA)
            conn.commit()

    # ---- pages ----------------------------------------------------------
    def get_page_sync(self, url: str) -> PageCacheEntry | None:
        with self._lock:
            conn = self._connect()
            row = conn.execute(
                "SELECT url, page_json, stored_at, etag, last_modified FROM pages WHERE url = ?",
                (url,),
            ).fetchone()
        if row is None:
            return None
        try:
            page = json.loads(row[1])
        except json.JSONDecodeError:
            return None
        return PageCacheEntry(url=row[0], page=page, stored_at=row[2], etag=row[3], last_modified=row[4])

    async def get_page(self, url: str) -> PageCacheEntry | None:
        return await asyncio.to_thread(self.get_page_sync, url)

    def set_page_sync(
        self,
        url: str,
        page: dict[str, Any],
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO pages(url, page_json, stored_at, etag, last_modified) VALUES(?,?,?,?,?) "
                "ON CONFLICT(url) DO UPDATE SET page_json=excluded.page_json, stored_at=excluded.stored_at, "
                "etag=excluded.etag, last_modified=excluded.last_modified",
                (url, json.dumps(page, ensure_ascii=False), time.time(), etag, last_modified),
            )
            conn.commit()

    async def set_page(
        self,
        url: str,
        page: dict[str, Any],
        *,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> None:
        await asyncio.to_thread(self.set_page_sync, url, page, etag=etag, last_modified=last_modified)

    def delete_page_sync(self, url: str) -> bool:
        with self._lock:
            conn = self._connect()
            cursor = conn.execute("DELETE FROM pages WHERE url = ?", (url,))
            conn.commit()
            return cursor.rowcount > 0

    async def delete_page(self, url: str) -> bool:
        return await asyncio.to_thread(self.delete_page_sync, url)

    # ---- generic key/value ---------------------------------------------
    def get_sync(self, key: str) -> Any | None:
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT value_json, expires_at FROM kv WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        if row[1] < time.time():
            return None
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            return None

    async def get(self, key: str) -> Any | None:
        return await asyncio.to_thread(self.get_sync, key)

    def set_sync(self, key: str, value: Any, *, ttl_s: float = 300.0) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO kv(key, value_json, stored_at, expires_at) VALUES(?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, stored_at=excluded.stored_at, "
                "expires_at=excluded.expires_at",
                (key, json.dumps(value, ensure_ascii=False), time.time(), time.time() + ttl_s),
            )
            conn.commit()

    async def set(self, key: str, value: Any, *, ttl_s: float = 300.0) -> None:
        await asyncio.to_thread(self.set_sync, key, value, ttl_s=ttl_s)

    # ---- maintenance ----------------------------------------------------
    def purge_sync(self, *, max_age_s: float) -> int:
        cutoff = time.time() - max_age_s
        with self._lock:
            conn = self._connect()
            removed = conn.execute("DELETE FROM pages WHERE stored_at < ?", (cutoff,)).rowcount
            conn.execute("DELETE FROM kv WHERE expires_at < ?", (time.time(),))
            conn.commit()
            return int(removed or 0)

    async def purge(self, *, max_age_s: float) -> int:
        return await asyncio.to_thread(self.purge_sync, max_age_s=max_age_s)

    def stats_sync(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            pages = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
            kv = conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0]
        size = self.path.stat().st_size if self.path.exists() else 0
        return {"pages": int(pages), "kv": int(kv), "size_bytes": size, "path": str(self.path)}

    async def stats(self) -> dict[str, Any]:
        return await asyncio.to_thread(self.stats_sync)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
