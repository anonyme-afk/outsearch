"""robots.txt support (user-agent ``*`` and ``outsearch``)."""

from __future__ import annotations

from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from ..fetch import Fetcher


class RobotsPolicy:
    """Caches robots.txt per origin. Fail-open for 404/410, fail-closed on 401/403."""

    def __init__(self, fetcher: Fetcher, user_agent: str = "outsearch") -> None:
        self.fetcher = fetcher
        self.user_agent = user_agent
        self._cache: dict[str, tuple[RobotFileParser | None, bool]] = {}

    async def _get_parser(self, origin: str) -> tuple[RobotFileParser | None, bool]:
        if origin in self._cache:
            return self._cache[origin]
        parser: RobotFileParser | None = None
        allow_all = True
        try:
            resp = await self.fetcher.fetch(
                f"{origin}/robots.txt",
                timeout_s=min(8.0, self.fetcher.config.timeout_s),
                max_bytes=512_000,
                retries=0,
            )
            if resp.status in {401, 403}:
                allow_all = False
            elif resp.status == 200 and resp.body:
                parser = RobotFileParser()
                parser.parse(resp.text.splitlines())
            # 404/410/5xx: no usable rules, fail open but conservative crawl delay applies.
        except Exception:
            parser = None
        self._cache[origin] = (parser, allow_all)
        return parser, allow_all

    async def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return False
        origin = f"{parts.scheme}://{parts.netloc}"
        parser, allow_all = await self._get_parser(origin)
        if parser is None:
            return allow_all
        try:
            # The most specific matching user-agent wins; falling back to "*"
            # must never override an explicit Disallow for our agent.
            return bool(parser.can_fetch(self.user_agent, url))
        except Exception:
            return allow_all

    async def crawl_delay(self, url: str) -> float:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        parser, _ = await self._get_parser(origin)
        if parser is None:
            return 0.0
        try:
            delay = parser.crawl_delay(self.user_agent) or parser.crawl_delay("*")
            return float(delay) if delay else 0.0
        except Exception:
            return 0.0
