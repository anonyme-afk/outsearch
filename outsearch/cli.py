"""`outsearch doctor` - fast self-diagnosis of the local installation.

Checks (bounded to ~2 s):
* Python version and package version
* installed optional extras (browser, pdf, vector, server)
* network reachability of the free sources (parallel HEAD/GET probes, 2 s max)
* SearXNG JSON API status if configured
* cache state (RAM stats, SQLite disk cache, size)

Each failed check prints the exact corrective action. Exit code 0 when all
critical checks pass, 1 otherwise.
"""

from __future__ import annotations

import asyncio
import os
import socket
import sys
import time
from dataclasses import dataclass
from typing import Any

from . import __version__

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
DIM = "\033[2m"
RESET = "\033[0m"


@dataclass(slots=True)
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str | None = None


def _color(status: str) -> str:
    return {"ok": GREEN, "warn": YELLOW, "fail": RED}.get(status, "")


def _tcp_probe(host: str, port: int = 443, timeout: float = 1.5) -> tuple[bool, float]:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, (time.perf_counter() - started) * 1000
    except OSError:
        return False, (time.perf_counter() - started) * 1000


async def _searx_probe(base: str, timeout: float = 1.5) -> tuple[int | None, str]:
    try:
        import aiohttp

        timeout_cfg = aiohttp.ClientTimeout(total=timeout)
        async with aiohttp.ClientSession(timeout=timeout_cfg, trust_env=False) as session:
            async with session.get(f"{base.rstrip('/')}/search", params={"q": "test", "format": "json"}) as resp:
                return resp.status, f"HTTP {resp.status}"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def run_checks(config: Any | None = None) -> list[Check]:
    from .config import Config

    cfg = config or Config.load()
    checks: list[Check] = []

    # 1. Python / version
    py_ok = sys.version_info >= (3, 11)
    checks.append(
        Check(
            "python",
            "ok" if py_ok else "fail",
            f"Python {sys.version.split()[0]} | outsearch {__version__}",
            None if py_ok else "Install Python 3.11 or newer.",
        )
    )

    # 2. Extras
    from .plugins import summary as plugin_summary

    for name, info in plugin_summary().items():
        if info["available"]:
            checks.append(Check(f"extra:{name}", "ok", f"{info['description']}"))
        elif name in {"html", "markdown"}:
            checks.append(Check(f"extra:{name}", "fail", f"missing ({info['description']})", str(info["install"])))
        else:
            checks.append(
                Check(
                    f"extra:{name}",
                    "warn",
                    f"optional, not installed ({info['description']})",
                    str(info["install"]),
                )
            )

    # 3. Network reachability of free providers (TCP only, bounded).
    hosts = [
        ("wikipedia", "en.wikipedia.org"),
        ("arxiv", "export.arxiv.org"),
        ("github", "api.github.com"),
        ("stackexchange", "api.stackexchange.com"),
        ("hackernews", "hn.algolia.com"),
        ("ecosia", "www.ecosia.org"),
        ("duckduckgo", "html.duckduckgo.com"),
    ]
    reachable = 0
    details: list[str] = []
    for name, host in hosts:
        ok, latency = _tcp_probe(host, 443, timeout=1.0)
        reachable += int(ok)
        details.append(f"{name}:{'ok' if ok else 'KO'}({latency:.0f}ms)")
    status = "ok" if reachable >= 4 else ("warn" if reachable >= 1 else "fail")
    checks.append(
        Check(
            "network",
            status,
            f"{reachable}/{len(hosts)} free sources reachable | " + ", ".join(details),
            None if status == "ok" else "Check outbound HTTPS access (proxy/firewall) or configure OUTSEARCH_SEARX_URL.",
        )
    )

    # 4. SearXNG if configured
    instances = list(cfg.search.searx_urls)
    if not instances and cfg.search.searx_url:
        instances = [cfg.search.searx_url]
    if instances:
        for base in instances[:3]:
            code, detail = asyncio.run(_searx_probe(base, timeout=1.5))
            if code == 200:
                checks.append(Check("searxng", "ok", f"{base} JSON API responds ({detail})"))
            elif code == 403:
                checks.append(
                    Check(
                        "searxng",
                        "fail",
                        f"{base} returned 403 - JSON API disabled",
                        "Enable 'json' in search.formats of SearXNG settings.yml and restart the container.",
                    )
                )
            else:
                checks.append(
                    Check(
                        "searxng",
                        "warn",
                        f"{base} - {detail}",
                        "Check that the SearXNG container is running and the URL is reachable.",
                    )
                )
    else:
        checks.append(
            Check(
                "searxng",
                "warn",
                "not configured (optional)",
                "Run the bundled SearXNG service (docker compose up -d searxng) and set OUTSEARCH_SEARX_URL=http://localhost:8080.",
            )
        )

    # 5. Cache state
    try:
        from .cache.disk import DiskCache

        cache = DiskCache(cfg.fetch.cache_db)
        stats = cache.stats_sync()
        cache.close()
        checks.append(
            Check(
                "cache",
                "ok",
                f"disk cache: {stats['pages']} page(s), {stats['kv']} kv, {stats['size_bytes'] // 1024} KiB at {stats['path']}",
            )
        )
    except Exception as exc:
        checks.append(Check("cache", "warn", f"disk cache unavailable: {type(exc).__name__}", "Check write permissions for OUTSEARCH_CACHE_DB."))

    # 6. Private data dir
    private_dir = cfg.private.data_dir
    writable = os.access(os.path.dirname(os.path.abspath(private_dir)) or ".", os.W_OK)
    checks.append(
        Check(
            "private_data",
            "ok" if writable else "warn",
            f"private dir: {private_dir}",
            None if writable else "Choose a writable OUTSEARCH_PRIVATE_DIR.",
        )
    )

    return checks


def doctor_main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="outsearch doctor", description="Diagnose the outsearch installation")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    checks = run_checks()
    elapsed = time.perf_counter() - started
    if args.json:
        import json
        from dataclasses import asdict

        print(json.dumps({"checks": [asdict(c) for c in checks], "elapsed_s": round(elapsed, 2)}, indent=2, ensure_ascii=False))
    else:
        print(f"outsearch doctor - {elapsed:.2f}s")
        for check in checks:
            color = _color(check.status)
            print(f"  {color}{check.status.upper():4}{RESET} {check.name:18} {check.detail}")
            if check.fix and check.status != "ok":
                print(f"       {DIM}-> {check.fix}{RESET}")
        critical = [c for c in checks if c.status == "fail"]
        print()
        if critical:
            print(f"{RED}{len(critical)} critical issue(s) found.{RESET}")
        else:
            print(f"{GREEN}All critical checks passed.{RESET}")
    return 1 if any(c.status == "fail" for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(doctor_main())
