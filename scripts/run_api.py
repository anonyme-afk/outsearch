"""Start the minimal REST API (Starlette/Uvicorn)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from outsearch.api.app import build_api
from outsearch.config import Config


def main() -> None:
    parser = argparse.ArgumentParser(description="outsearch REST API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(build_api(Config.load()), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
