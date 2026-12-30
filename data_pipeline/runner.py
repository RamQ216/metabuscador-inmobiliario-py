"""
CLI de ejecución nocturna y observabilidad para GitHub Actions (`python -m data_pipeline.runner`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
for p in (str(REPO_ROOT), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ejecuta el pipeline de ingesta inmobiliaria con contratos Pydantic y observabilidad."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Cantidad máxima de anuncios por portal (default: 25).",
    )
    fallback_group = parser.add_mutually_exclusive_group()
    fallback_group.add_argument(
        "--no-fallback",
        action="store_true",
        help="Desactiva lotes de respaldo ante bloqueo anti-bot/SPA vacío (modo estricto en vivo).",
    )
    fallback_group.add_argument(
        "--allow-fallback",
        action="store_true",
        help="Permite respaldo controlado si el portal bloquea IPs de datacenter.",
    )
    parser.add_argument(
        "--no-strict-exit",
        action="store_true",
        help="No devolver exit code != 0 aunque un portal quede en estado FAILED.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    allow_fallback: bool | None = None
    if args.no_fallback:
        allow_fallback = False
    elif args.allow_fallback:
        allow_fallback = True

    from app import create_app
    from scrapers.run_scrapers import ejecutar_pipeline_scraping

    app = create_app()
    with app.app_context():
        summary = ejecutar_pipeline_scraping(
            limite=args.limit,
            allow_fallback=allow_fallback,
            strict_exit=False,
        )

    print(json.dumps(summary, indent=2, ensure_ascii=False))

    for run in summary.get("pipeline_runs", []):
        status = run.get("status")
        portal = run.get("portal")
        err = run.get("error_summary")
        if status == "PARTIAL" and err:
            print(f"::warning title=Alerta Calidad/Volumen ({portal})::{err}", file=sys.stderr)
        elif status == "FAILED":
            print(f"::error title=Fallo Pipeline ({portal})::{err}", file=sys.stderr)

    if summary.get("has_failures") and not args.no_strict_exit:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
