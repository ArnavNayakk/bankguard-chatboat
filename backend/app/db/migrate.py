"""Programmatic Alembic upgrade (used at startup and by scripts). CLI equivalent:
    cd backend && alembic upgrade head"""

from __future__ import annotations

import threading
from pathlib import Path

from alembic import command
from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parents[2]

# Alembic's command API is not thread-safe: it installs and then deletes module-level proxies
# (alembic.context / alembic.op) around each run. Two concurrent upgrades -- e.g. an evaluation run and a
# security-lab batch building their sandbox databases in worker threads at the same time -- remove each
# other's proxy and fail with KeyError('script'). Migrations are short, so they are simply serialised.
_MIGRATION_LOCK = threading.Lock()


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_to_head(url: str) -> None:
    with _MIGRATION_LOCK:
        command.upgrade(alembic_config(url), "head")
