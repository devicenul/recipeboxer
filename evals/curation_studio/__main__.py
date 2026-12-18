"""CLI entrypoint for RecipeBoxer Eval Curation Studio."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import List, Optional, Tuple
from urllib.parse import urlencode
import webbrowser

import uvicorn

from evals.curation_studio.server import create_app


def build_studio_url(
    host: str,
    port: int,
    *,
    tab: Optional[str] = None,
    run: Optional[str] = None,
    tier: Optional[str] = None,
    deck: Optional[str] = None,
    mode: Optional[str] = None,
    filter_mode: Optional[str] = None,
    item: Optional[str] = None,
    session: Optional[str] = None,
) -> str:
    """Builds the local Eval Curation Studio URL with optional deep-link query params."""
    base = f"http://{host}:{port}"
    effective_tab = tab.strip() if tab and tab.strip() else None
    if effective_tab is None:
        if (run and run.strip()) or (filter_mode and filter_mode.strip()):
            effective_tab = "outputs"
        elif session and session.strip():
            effective_tab = "builder"
        elif (tier and tier.strip()) or (mode and mode.strip()):
            effective_tab = "spotcheck"

    raw_params: List[Tuple[str, Optional[str]]] = [
        ("tab", effective_tab),
        ("run", run.strip() if run else None),
        ("tier", tier.strip().upper() if tier else None),
        ("deck", deck.strip() if deck else None),
        ("mode", mode.strip() if mode else None),
        ("filter", filter_mode.strip() if filter_mode else None),
        ("item", item.strip() if item else None),
        ("session", session.strip() if session else None),
    ]
    params = [(k, v) for k, v in raw_params if v]
    if not params:
        return base
    return f"{base}/?{urlencode(params)}"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="evals.curation_studio",
        description="Local web tool for spot-checking GT vaults and building new eval decks",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument(
        "--feedback-dir",
        type=Path,
        default=None,
        help="External directory outside repo for reviews & staged drafts (default: ~/.cache/recipeboxer_curation)",
    )
    parser.add_argument(
        "--identity",
        type=Path,
        default=None,
        help="Path to age identity key (default: ~/.config/recipeboxer/age.key)",
    )
    parser.add_argument(
        "--tab",
        choices=["spotcheck", "outputs", "builder"],
        default=None,
        help="Initial workspace tab to open",
    )
    parser.add_argument(
        "--run",
        default=None,
        help="Eval run name for Final Output Review (e.g. phase3_t3_batch; implies --tab outputs)",
    )
    parser.add_argument(
        "--tier",
        default=None,
        help="Vault tier for Spot-Check Reviewer (e.g. T3)",
    )
    parser.add_argument(
        "--deck",
        default=None,
        help="Deck ID to select (e.g. d01)",
    )
    parser.add_argument(
        "--mode",
        choices=["sample", "all", "unreviewed", "needs_edits"],
        default=None,
        help="Spot-Check view mode",
    )
    parser.add_argument(
        "--filter",
        dest="filter_mode",
        choices=["all", "matched", "low_score", "unmatched", "omitted", "excluded"],
        default=None,
        help="Final Output Review filter (implies --tab outputs)",
    )
    parser.add_argument(
        "--item",
        default=None,
        help="Optional recipe ID, pred ID, or output item key to select initially",
    )
    parser.add_argument(
        "--session",
        default=None,
        help="Optional Eval Set Builder session ID (implies --tab builder)",
    )
    parser.add_argument("--open", action="store_true", help="Open browser automatically on launch")
    args = parser.parse_args(argv)

    app = create_app(feedback_dir=args.feedback_dir, identity_path=args.identity)
    url = build_studio_url(
        args.host,
        args.port,
        tab=args.tab,
        run=args.run,
        tier=args.tier,
        deck=args.deck,
        mode=args.mode,
        filter_mode=args.filter_mode,
        item=args.item,
        session=args.session,
    )
    print(f"RecipeBoxer Eval Curation Studio listening at {url}")
    if args.open:
        webbrowser.open(url)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
