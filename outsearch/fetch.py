"""Async HTTP fetcher with SSRF-safe redirects, byte limits and retries."""

from __future__ import annotations

import asyncio
import os
import random
import ssl
import time
from dataclasses import dataclass
from typing import Any

import aiohttp

from .config import FetchConfig
from .errors import FetchError, SecurityError, TimeoutError_
from .security.ssrf import SafeResolver, SSRFGuard, validate_url_syntax


@dataclass(slots=True)
class RawResponse:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    body: bytes
    content_type: str
    elapsed_ms: float
    truncated: bool = False

    @property
    def text(self) -> str:
        return decode_body(self.body, self.content_type, self.headers.get("content-type", ""))


def _charset_from_header(content_type_header: str) -> str | None:
    for part in content_type_header.split(";")[1:]:
        part = part.strip()
        if part.lower().startswith("charset="):
            return part.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def decode_body(body: bytes, content_type: str, raw_content_type: str = "") -> str:
    charset = _charset_from_header(raw_content_type)
    if not charset and content_type in {"text/html", "application/xhtml+xml"}:
        head = body[:4096].decode("ascii", errors="ignore").lower()
        marker = head.find("charset=")
        if marker >= 0:
            charset = head[marker + 8 : marker + 40].split('"')[0].split("'")[0].split(";")[0].split(">")[0].strip()
    for candidate in (charset, "utf-8", "windows-1252", "latin-1"):
        if not candidate:
            continue
        try:
            return body.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


def normalize_content_type(raw: str) -> str:
    return (raw or "").split(";", 1)[0].strip().lower()


def build_ssl_context() -> ssl.SSLContext:
    """Strict TLS context using the OS trust store plus certifi roots.

    The OS store covers platforms (and some CDNs) whose intermediate chain is
    present in the system store but not in certifi; certifi covers minimal
    containers that have no OS store. Verification is never disabled.
    """
    context = ssl.create_default_context()
    try:
        import certifi

        context.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return context


class Fetcher:
    """Reusable aiohttp client. Create one per application/engine instance."""

    def __init__(self, config: FetchConfig | None = None, guard: SSRFGuard | None = None) -> None:
        self.config = config or FetchConfig()
        self.guard = guard or SSRFGuard(
            allow_private_networks=self.config.allow_private_networks,
            allowed_private_hosts=self.config.allowed_private_hosts,
        )
        self._session: aiohttp.ClientSession | None = None
        self._session_lock = asyncio.Lock()
        # Offline replay/record (VCR): set OUTSEARCH_REPLAY=/path/to/cassette.jsonl
        # to avoid any network I/O, or OUTSEARCH_RECORD=/path to record live traffic.
        self._replay: Any | None = None
        self._recorder: Any | None = None
        replay_path = os.environ.get("OUTSEARCH_REPLAY")
        record_path = os.environ.get("OUTSEARCH_RECORD")
        if replay_path:
            from .benchmarks.replay import ReplayTransport

            self._replay = ReplayTransport(replay_path, miss_policy=os.environ.get("OUTSEARCH_REPLAY_MISS", "error"))
        if record_path:
            from .benchmarks.replay import Recorder

            self._recorder = Recorder(record_path)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is not None and not self._session.closed:
            return self._session
        async with self._session_lock:
            if self._session is None or self._session.closed:
                connector = aiohttp.TCPConnector(
                    resolver=SafeResolver(self.guard),
                    limit=32,
                    limit_per_host=6,
                    ttl_dns_cache=60,
                    ssl=build_ssl_context(),
                )
                timeout = aiohttp.ClientTimeout(total=self.config.timeout_s)
                self._session = aiohttp.ClientSession(
                    connector=connector,
                    timeout=timeout,
                    headers={"User-Agent": self.config.user_agent, "Accept": "*/*"},
                    trust_env=False,
                    auto_decompress=True,
                )
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None
        if self._recorder is not None:
            try:
                self._recorder.save()
            except Exception:
                pass
            self._recorder = None

    async def __aenter__(self) -> Fetcher:
        await self._get_session()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        data: dict[str, str] | bytes | None = None,
        timeout_s: float | None = None,
        max_bytes: int | None = None,
        retries: int = 1,
        validate: bool = True,
    ) -> RawResponse:
        if validate:
            await self.guard.validate_url(url)
        else:
            validate_url_syntax(url)
        if self._replay is not None:
            body_bytes = data.encode() if isinstance(data, str) else data if isinstance(data, bytes) else None
            return await asyncio.to_thread(
                self._replay.fetch, url, method=method, body=body_bytes
            )
        started = time.perf_counter()
        timeout_s = timeout_s or self.config.timeout_s
        max_bytes = max_bytes or self.config.max_bytes
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                result = await self._fetch_once(
                    url,
                    method=method,
                    headers=headers,
                    data=data,
                    timeout_s=timeout_s,
                    max_bytes=max_bytes,
                    started=started,
                )
                if self._recorder is not None:
                    body_bytes = data.encode() if isinstance(data, str) else data if isinstance(data, bytes) else None
                    self._recorder.record(url, result, method=method, body=body_bytes)
                return result
            except (SecurityError, FetchError, TimeoutError_) as exc:
                last_error = exc
                if isinstance(exc, SecurityError):
                    raise
                if attempt < retries:
                    await asyncio.sleep(0.3 * (2**attempt) + random.uniform(0, 0.2))
                    continue
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # network-level errors
                last_error = exc
                if attempt < retries:
                    await asyncio.sleep(0.3 * (2**attempt) + random.uniform(0, 0.2))
                    continue
                raise FetchError(f"Fetch failed for {url}: {exc}") from exc
        raise FetchError(f"Fetch failed for {url}: {last_error}") from last_error

    async def _fetch_once(
        self,
        url: str,
        *,
        method: str,
        headers: dict[str, str] | None,
        data: dict[str, str] | bytes | None,
        timeout_s: float,
        max_bytes: int,
        started: float,
    ) -> RawResponse:
        session = await self._get_session()
        current = url
        request_headers = dict(headers or {})
        for hop in range(self.config.max_redirects + 1):
            try:
                async with session.request(
                    method,
                    current,
                    headers=request_headers,
                    data=data,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=timeout_s),
                ) as resp:
                    if resp.status in {301, 302, 303, 307, 308}:
                        location = resp.headers.get("Location")
                        if not location:
                            raise FetchError(f"Redirect without Location from {current}")
                        if hop >= self.config.max_redirects:
                            raise FetchError(f"Too many redirects (>{self.config.max_redirects})")
                        target = aiohttp.helpers.urljoin(current, location)
                        await self.guard.validate_url(target)
                        current = target
                        if resp.status == 303 and method not in {"GET", "HEAD"}:
                            method, data = "GET", None
                        continue
                    if resp.status == 429 or 500 <= resp.status < 600:
                        retry_after = resp.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            await asyncio.sleep(min(float(retry_after), 5.0))
                        raise FetchError(f"HTTP {resp.status} from {current}")
                    body, truncated = await self._read_limited(resp, max_bytes)
                    content_type = normalize_content_type(resp.headers.get("Content-Type", ""))
                    return RawResponse(
                        url=url,
                        final_url=str(resp.url),
                        status=resp.status,
                        headers={k.lower(): v for k, v in resp.headers.items()},
                        body=body,
                        content_type=content_type,
                        elapsed_ms=(time.perf_counter() - started) * 1000,
                        truncated=truncated,
                    )
            except (SecurityError, FetchError, TimeoutError_):
                raise
            except TimeoutError as exc:
                raise TimeoutError_(f"Timed out fetching {current}") from exc
            except aiohttp.ClientError as exc:
                raise FetchError(f"HTTP client error for {current}: {exc}") from exc
        raise FetchError(f"Too many redirects for {url}")

    async def _read_limited(self, resp: aiohttp.ClientResponse, max_bytes: int) -> tuple[bytes, bool]:
        length_header = resp.headers.get("Content-Length")
        if length_header and length_header.isdigit() and int(length_header) > max_bytes:
            # Still read a bounded prefix so callers can see something, and flag truncation.
            pass
        chunks: list[bytes] = []
        total = 0
        truncated = False
        async for chunk in resp.content.iter_chunked(65536):
            if not chunk:
                continue
            remaining = max_bytes - total
            if remaining <= 0:
                truncated = True
                break
            if len(chunk) > remaining:
                chunks.append(chunk[:remaining])
                total += remaining
                truncated = True
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks), truncated

    async def head(self, url: str, *, timeout_s: float | None = None) -> RawResponse:
        return await self.fetch(url, method="HEAD", timeout_s=timeout_s, retries=0)
