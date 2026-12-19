"""Command-line entry points.

``opportunity-agent discover`` runs one discovery pass over the stored
search profile — the same pass the in-process scheduler and
``POST /discovery/run`` perform — so local users (or cron) can drive
discovery without the API server staying up. Exit code 2 means no stored
profile exists yet.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence

from . import db
from .api.main import _discovery_once


async def _run_discover(limit: int, explain_top_n: int) -> dict | None:
    return await _discovery_once(limit=limit, explain_top_n=explain_top_n)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opportunity-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)
    discover = subparsers.add_parser(
        "discover", help="Run one discovery pass over the stored search profile"
    )
    discover.add_argument("--limit", type=int, default=100, help="Ranked results to return (1-500)")
    discover.add_argument(
        "--explain-top-n", type=int, default=0, help="LLM explanations for top results (0-10)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "discover":
        if not 1 <= args.limit <= 500:
            parser.error("--limit must be between 1 and 500")
        if not 0 <= args.explain_top_n <= 10:
            parser.error("--explain-top-n must be between 0 and 10")
        db.init_db()
        result = asyncio.run(_run_discover(args.limit, args.explain_top_n))
        if result is None:
            print(
                "No stored search profile. Save one via PUT /profile or the UI first.",
                file=sys.stderr,
            )
            return 2
        print(json.dumps({
            "sources": result["sources"],
            "ranked_count": result["ranked_count"],
            "llm_explanations": result["llm_explanations"],
        }, indent=2))
        return 0
    parser.error(f"unknown command: {args.command}")
    return 2  # unreachable; parser.error exits


if __name__ == "__main__":
    raise SystemExit(main())
