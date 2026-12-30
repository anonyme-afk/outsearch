"""Offline replay (VCR-style) for deterministic benchmarks.

Record once, replay thousands of times. A cassette stores raw HTTP exchanges
keyed by a normalised request (method, URL without volatile tracking params,
body digest). Replay performs no network I/O, so ranking, parsing and extraction
can be tested in seconds.

Usage::

    from outsearch.benchmarks.replay import Recorder, ReplayTransport

    # Recording a live session
    recorder = Recorder("cassettes/provider_duckduckgo.jsonl")
    response = await recorder.fetch(fetcher, url)

    # Replaying
    transport = ReplayTransport("cassettes/provider_duckduckgo.jsonl")
    response = transport.fetch(url)

Security: cassettes are local data. Bodies are stored as UTF-8 text when
decodable, else base64, with a size cap to avoid huge PDFs in git.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..fetch import RawResponse


def normalise_url(url: str) -> str:
    """Drop fragments and volatile tracking parameters so replays hit the same key."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    drop_prefixes = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "_", "cb", "cachebuster")
    kept = []
    if parts.query:
        for pair in parts.query.split("&"):
            key = pair.split("=", 1)[0].lower()
            if key.startswith(drop_prefixes) or key in {"ref", "source", "via", "ts"}:
                continue
            kept.append(pair)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "&".join(sorted(kept)), ""))


def request_key(*, method: str, url: str, body: bytes | None = None) -> str:
    payload = f"{method.upper()} {normalise_url(url)}"
    if body:
        payload += " " + hashlib.sha256(body).hexdigest()
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _encode_body(body: bytes) -> dict[str, Any]:
    try:
        return {"encoding": "utf-8", "data": body.decode("utf-8")}
    except UnicodeDecodeError:
        return {"encoding": "base64", "data": base64.b64encode(body).decode("ascii")}


def _decode_body(record: dict[str, Any]) -> bytes:
    if record.get("encoding") == "base64":
        return base64.b64decode(record.get("data", ""))
    return str(record.get("data", "")).encode("utf-8")


class CassetteError(RuntimeError):
    pass


class ReplayTransport:
    """Synchronous, offline transport readable by the fetcher and providers."""

    def __init__(self, path: str | Path, *, miss_policy: str = "error") -> None:
        self.path = Path(path)
        self.miss_policy = miss_policy  # error | empty
        self._records: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            raise CassetteError(f"Cassette not found: {self.path}")
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                self._records[record["key"]] = record

    def __len__(self) -> int:
        return len(self._records)

    def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        body: bytes | None = None,
        timeout_s: float | None = None,
    ) -> RawResponse:
        key = request_key(method=method, url=url, body=body)
        record = self._records.get(key)
        if record is None:
            if self.miss_policy == "empty":
                return RawResponse(
                    url=url, final_url=url, status=404, headers={}, body=b"",
                    content_type="text/plain", elapsed_ms=0.0,
                )
            raise CassetteError(f"Cassette miss for {method} {normalise_url(url)}")
        response = record["response"]
        return RawResponse(
            url=response.get("url", url),
            final_url=response.get("final_url", url),
            status=int(response.get("status", 200)),
            headers=dict(response.get("headers", {})),
            body=_decode_body(response),
            content_type=response.get("content_type", "text/html"),
            elapsed_ms=0.0,
            truncated=bool(response.get("truncated", False)),
        )


class Recorder:
    """Records live fetches into a JSONL cassette."""

    def __init__(self, path: str | Path, *, max_body_bytes: int = 2_000_000) -> None:
        self.path = Path(path)
        self.max_body_bytes = max_body_bytes
        self.records: list[dict[str, Any]] = []

    async def fetch(self, fetcher: Any, url: str, *, method: str = "GET", body: bytes | None = None, **kwargs: Any) -> RawResponse:
        started = time.perf_counter()
        response = await fetcher.fetch(url, method=method, data=body, **kwargs)
        record_body = response.body[: self.max_body_bytes]
        self.records.append(
            {
                "key": request_key(method=method, url=url, body=body),
                "request": {"method": method, "url": url, "body_sha256": hashlib.sha256(body).hexdigest() if body else None},
                "response": {
                    "url": response.url,
                    "final_url": response.final_url,
                    "status": response.status,
                    "headers": {
                        k: v for k, v in response.headers.items()
                        if k.lower() in {"content-type", "etag", "last-modified", "location", "cache-control"}
                    },
                    "content_type": response.content_type,
                    "truncated": response.truncated or len(response.body) > self.max_body_bytes,
                    **_encode_body(record_body),
                },
                "recorded_at": time.time(),
                "live_elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            }
        )
        return response

    def record(self, url: str, response: RawResponse, *, method: str = "GET", body: bytes | None = None) -> None:
        """Record an already-fetched response (used by the fetcher hook)."""
        record_body = response.body[: self.max_body_bytes]
        self.records.append(
            {
                "key": request_key(method=method, url=url, body=body),
                "request": {"method": method, "url": url, "body_sha256": hashlib.sha256(body).hexdigest() if body else None},
                "response": {
                    "url": response.url,
                    "final_url": response.final_url,
                    "status": response.status,
                    "headers": {
                        k: v for k, v in response.headers.items()
                        if k.lower() in {"content-type", "etag", "last-modified", "location", "cache-control"}
                    },
                    "content_type": response.content_type,
                    "truncated": response.truncated or len(response.body) > self.max_body_bytes,
                    **_encode_body(record_body),
                },
                "recorded_at": time.time(),
            }
        )

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            for record in self.records:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return self.path
