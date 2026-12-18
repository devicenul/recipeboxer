"""CLI entrypoint for RecipeBoxer Eval Curation Studio."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import List, Optional
import webbrowser

import uvicorn

from evals.curation_studio.server import create_app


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
    parser.add_argument("--open", action="store_true", help="Open browser automatically on launch")
    args = parser.parse_args(argv)

    app = create_app(feedback_dir=args.feedback_dir, identity_path=args.identity)
    url = f"http://{args.host}:{args.port}"
    print(f"RecipeBoxer Eval Curation Studio listening at {url}")
    if args.open:
        webbrowser.open(url)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
