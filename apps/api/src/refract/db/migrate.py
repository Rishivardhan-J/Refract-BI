"""Run Alembic programmatically (app startup and tests) or via `python -m refract.db.migrate [up|down]`."""
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

from .engine import get_engine


def _cfg() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return cfg


def upgrade(rev: str = "head") -> None:
    with get_engine().begin() as conn:
        cfg = _cfg()
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, rev)


def downgrade(rev: str = "base") -> None:
    with get_engine().begin() as conn:
        cfg = _cfg()
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, rev)


if __name__ == "__main__":
    {"up": upgrade, "down": downgrade}[sys.argv[1] if len(sys.argv) > 1 else "up"]()
