"""argparse entry points for the moodboard CLI."""

from __future__ import annotations

import argparse
import logging

from moodboard import config

log = logging.getLogger("moodboard.cli")

SOURCES = ["youtube", "instagram", "tiktok", "meta_ads", "awards", "pinterest"]


def cmd_validate_env(args: argparse.Namespace) -> int:
    # Must exit 0 always, never traceback — this is the first thing a user
    # runs and it has to work with nothing configured.
    try:
        for name, required, hint in config.ENV_KEYS:
            if config.env(name):
                print(f"{name:<22} FOUND")
            else:
                tag = "MISSING" if required else "MISSING (optional)"
                print(f"{name:<22} {tag} — {hint}")
        provider = config.llm_provider()
        if provider:
            print(f"\nLLM provider: {provider}")
        else:
            print(
                "\nLLM provider: NONE — set ANTHROPIC_API_KEY or GEMINI_API_KEY "
                "(Gemini has a free tier)"
            )
    except Exception as exc:  # pragma: no cover - belt and braces per spec
        print(f"validate-env hit an internal error ({exc}); fix moodboard/config.py")
    return 0


def cmd_expand(args: argparse.Namespace) -> int:
    from moodboard import expand as expand_mod
    from moodboard.llm import LLMJsonError

    if config.llm_provider() is None:
        print(
            "no LLM key found — set ANTHROPIC_API_KEY or GEMINI_API_KEY in .env "
            "(run `moodboard validate-env` for instructions)"
        )
        return 1
    brief = expand_mod.load_brief(args.brief)
    run_dir = config.new_run_dir()
    try:
        plan = expand_mod.expand(brief, run_dir)
    except LLMJsonError as exc:
        print(f"expansion failed: {exc}")
        print(f"raw model output saved under {run_dir / 'errors'}")
        return 1
    print(plan.model_dump_json(indent=2))
    print(f"\nrun dir: {run_dir}")
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    from moodboard import expand as expand_mod
    from moodboard.adapters import REGISTRY

    if config.llm_provider() is None:
        print("no LLM key found — fetch needs a QueryPlan, which needs expansion")
        return 1
    brief = expand_mod.load_brief(args.brief)
    run_dir = config.new_run_dir()
    plan = expand_mod.expand(brief, run_dir)
    adapter = REGISTRY[args.source](run_dir, force=args.force)
    items = adapter.fetch(plan, args.limit)
    print(f"{args.source}: {len(items)} items")
    error_file = run_dir / "errors" / f"{args.source}.json"
    if error_file.exists():
        print(f"degraded — {error_file.read_text()}")
    print(f"run dir: {run_dir}")
    return 0 if items else 1


def cmd_run(args: argparse.Namespace) -> int:
    import json

    from moodboard.pipeline import run_pipeline

    if config.llm_provider() is None:
        print("no LLM key found — set ANTHROPIC_API_KEY or GEMINI_API_KEY in .env")
        return 1
    try:
        report = run_pipeline(
            args.brief, dry_run=args.dry_run, from_cache=args.from_cache, force=args.force
        )
    except FileNotFoundError as exc:
        print(f"run failed: {exc}")
        return 1

    print("\n=== run report ===")
    print(json.dumps(report, indent=2))
    kept, wanted = report["kept_total"], report["references_wanted"]
    platforms = report["platforms_on_board"]
    ok = kept >= wanted and len(platforms) >= 3 and report["annotated_pct"] == 100.0
    print(
        f"\nkept {kept}/{wanted} across {len(platforms)} platforms "
        f"({', '.join(platforms)}); {report['annotated_pct']}% annotated; "
        f"wall {report['wall_time_sec']}s"
    )
    if report.get("shortfall"):
        print(f"shortfall explained: {report['shortfall']['per_source_reasons']}")
    return 0 if ok or report.get("shortfall") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moodboard",
        description="Campaign brief (YAML) -> ranked, annotated Notion mood board.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser(
        "validate-env", help="report FOUND/MISSING for every required env key"
    )
    p_validate.set_defaults(func=cmd_validate_env)

    p_expand = sub.add_parser("expand", help="turn a brief into a QueryPlan")
    p_expand.add_argument("--brief", required=True, help="path to a brief YAML")
    p_expand.set_defaults(func=cmd_expand)

    p_fetch = sub.add_parser("fetch", help="fetch references from one source")
    p_fetch.add_argument("--brief", required=True, help="path to a brief YAML")
    p_fetch.add_argument("--source", required=True, choices=SOURCES)
    p_fetch.add_argument("--limit", type=int, default=None)
    p_fetch.add_argument("--force", action="store_true", help="override the Apify cost guardrail")
    p_fetch.set_defaults(func=cmd_fetch)

    p_run = sub.add_parser("run", help="full pipeline: expand -> fetch -> notion")
    p_run.add_argument("--brief", required=True, help="path to a brief YAML")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--from-cache", metavar="RUN_ID", default=None)
    p_run.add_argument("--force", action="store_true", help="override the Apify cost guardrail")
    p_run.set_defaults(func=cmd_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    config.setup_logging()
    args = build_parser().parse_args(argv)
    return args.func(args)
