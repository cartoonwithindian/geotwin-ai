"""Command-line entry point: ``geotwin``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from core.config import get_settings
from core.logging import configure_logging
from database.session import init_db


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="geotwin", description="GeoTwin AI backend")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Run the FastAPI server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")

    sub.add_parser("init-db", help="Create database tables and runtime directories")

    create = sub.add_parser("create-project", help="Create a research project")
    create.add_argument("--name", required=True)
    create.add_argument("--query", default=None)
    create.add_argument("--latitude", type=float, default=None)
    create.add_argument("--longitude", type=float, default=None)

    research = sub.add_parser("research", help="Run research synchronously")
    research.add_argument("project_id")

    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging("DEBUG" if settings.environment == "development" else "INFO")
    settings.ensure_directories()

    if args.command == "serve":
        import uvicorn

        uvicorn.run(
            "backend.main:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
        return 0

    init_db(settings)
    if args.command == "init-db":
        print(f"Database ready: {settings.database_url}")
        return 0

    if args.command == "create-project":
        from backend.services.project_service import create_project
        from database.session import session_scope

        with session_scope() as session:
            project = create_project(
                session,
                name=args.name,
                query=args.query or args.name,
                latitude=args.latitude,
                longitude=args.longitude,
            )
            print(json.dumps({"project_id": project.id, "name": project.name}))
        return 0

    if args.command == "research":
        from agents.orchestrator import ResearchOrchestrator

        try:
            report = asyncio.run(ResearchOrchestrator(settings=settings).run(args.project_id))
        except Exception as exc:
            print(f"Research failed: {exc}", file=sys.stderr)
            return 1
        if report is None:
            print("Research produced no report.", file=sys.stderr)
            return 1
        print(json.dumps(report.get("stats", {}), indent=2))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
