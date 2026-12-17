"""CLI 入口：`python -m driveops [serve | seed-demo | version]`。"""

from __future__ import annotations

import argparse
import sys


def _serve() -> int:
    import uvicorn

    from .config import load_config

    cfg = load_config()
    uvicorn.run(
        "driveops.app:create_app",
        factory=True,
        host=cfg.host,
        port=cfg.port,
        log_level=cfg.log_level,
    )
    return 0


def _seed_demo() -> int:
    from . import db, i18n, migrations
    from .config import load_config
    from .services.demo import seed_demo_data

    cfg = load_config()
    conn = db.connect(cfg)
    try:
        migrations.run_migrations(conn)
        summary = seed_demo_data(conn, cfg)
    finally:
        conn.close()
    print(i18n.t("cli.demo_done"))
    for key, value in summary.items():
        print(f"  {key}: {value}")
    return 0


def _version() -> int:
    from .version import __version__
    print(__version__)
    return 0


def main(argv: list[str] | None = None) -> int:
    from . import i18n

    parser = argparse.ArgumentParser(prog="driveops", description=i18n.t("cli.description"))
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help=i18n.t("cli.serve_help"))
    sub.add_parser("seed-demo", help=i18n.t("cli.seed_demo_help"))
    sub.add_parser("version", help=i18n.t("cli.version_help"))

    args = parser.parse_args(argv)
    command = args.command or "serve"
    if command == "serve":
        return _serve()
    if command == "seed-demo":
        return _seed_demo()
    if command == "version":
        return _version()
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
