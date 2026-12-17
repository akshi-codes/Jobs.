from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from .config import load_config
from .models import now_utc
from .pipeline import run
from .sheets import SetupError, SheetStore
from .sources import HIREBASE_CAPABILITY, HIREBASE_PROVIDER, SourceError, build_source

log = logging.getLogger("jobbot")


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env reader for local runs; real environment variables win."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    source = build_source(args.source or os.environ.get("JOBBOT_SOURCE") or cfg.source)
    store = None if args.no_sheet else SheetStore.from_env()
    now = now_utc()
    report = run(cfg, source, store, dry_run=args.dry_run, max_jobs=args.max_jobs, now=now)

    text = report.markdown(now)
    print(text)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    return 1 if report.errors else 0


def cmd_inspect(args: argparse.Namespace) -> int:
    """Print the live Alexandria contract (inputs, response, price) for hirebase/jobs/search. Free."""
    from firecrawl import Firecrawl

    key = os.environ.get("FIRECRAWL_API_KEY")
    if not key:
        raise SourceError("FIRECRAWL_API_KEY is not set")
    fc = Firecrawl(api_key=key)
    data = fc.find_tools(providers=[HIREBASE_PROVIDER], level="tools", expand=["options", "response"])
    items = [i for i in data.items if HIREBASE_CAPABILITY in json.dumps(i, default=str)] or data.items
    print(json.dumps(items, indent=2, default=str))
    return 0


def cmd_check_sheet(args: argparse.Namespace) -> int:
    """Open the sheet with the service account and create the tabs. Spends no credits."""
    store = SheetStore.from_env()
    store.ensure_tabs()
    state = store.load_state()
    print(f"Sheet OK: '{store.sh.title}'. Tabs ready. Seen jobs in state: {len(state.seen)}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobbot", description="Daily job search bot")
    parser.add_argument("--config", default="config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="fetch, filter, score and write to the sheet")
    p_run.add_argument("--dry-run", action="store_true", help="fetch and print, but write nothing")
    p_run.add_argument("--no-sheet", action="store_true", help="skip Google Sheets entirely (implies a dry run)")
    p_run.add_argument("--max-jobs", type=int, default=None, help="lower the per-run job cap")
    p_run.add_argument("--source", choices=["alexandria", "hirebase"], default=None)
    p_run.set_defaults(func=cmd_run)

    sub.add_parser("inspect", help="show the live hirebase/jobs/search contract (free)").set_defaults(func=cmd_inspect)
    sub.add_parser("check-sheet", help="verify sheet access and create tabs (free)").set_defaults(func=cmd_check_sheet)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv()
    try:
        return args.func(args)
    except (SourceError, SetupError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
