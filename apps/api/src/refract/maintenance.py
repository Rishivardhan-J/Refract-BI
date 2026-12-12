"""`python -m refract.maintenance [--dry-run]`: one sweep of expired uploads, dead share snapshots, stale `.stage/`
dirs, orphan files and old runs. The API also runs it on a timer (REFRACT_MAINTENANCE_INTERVAL_MIN)."""
import argparse
import json

from .data import lifecycle
from .db import migrate


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="count what would be removed, remove nothing")
    ap.add_argument("--orphan-dirs", action="store_true", default=None,
                    help="also delete data directories this database does not know about (only if it is the "
                         "database these files belong to!)")
    args = ap.parse_args()
    migrate.upgrade()
    print(json.dumps(lifecycle.sweep(dry_run=args.dry_run, orphan_dirs=args.orphan_dirs), indent=2))


if __name__ == "__main__":
    main()
