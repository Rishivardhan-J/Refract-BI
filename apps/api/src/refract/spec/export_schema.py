"""Write the JSON Schema consumed by the web app: `uv run python -m refract.spec.export_schema`."""

import json
from pathlib import Path

from .dashboard import DashboardSpec

OUT = Path(__file__).resolve().parents[5] / "packages" / "spec" / "dashboard.schema.json"


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(DashboardSpec.model_json_schema(), indent=2) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
