"""Eval harness. Compares result sets (not SQL text) against reference answers.

Usage: uv run --project apps/api python evals/run.py [--system stub|<module:callable>]
The `stub` system answers with the reference SQL, proving the harness and sandbox
end to end (M0). Real systems implement `answer(question, dataset) -> sql`.
"""
import argparse
import importlib
import json
import sys
from pathlib import Path

from refract.sandbox.executor import run_query

HERE = Path(__file__).parent


def stub_answer(item: dict) -> str:
    return item["reference_sql"]


def _norm(rows: list[tuple]) -> list[tuple]:
    out = [tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows]
    return sorted(out, key=lambda r: tuple(str(x) for x in r))


def load_system(name: str):
    if name == "stub":
        return stub_answer
    mod, fn = name.split(":")
    return getattr(importlib.import_module(mod), fn)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="stub")
    ap.add_argument("--min-accuracy", type=float, default=1.0)
    args = ap.parse_args()

    system = load_system(args.system)
    items = json.loads((HERE / "questions.json").read_text())
    passed, report = 0, []
    for it in items:
        ds = {it["dataset"]: HERE / "datasets" / f"{it['dataset']}.parquet"}
        expected = run_query(it["reference_sql"], ds)
        try:
            got = run_query(system(it), ds)
            ok = _norm(got.rows) == _norm(expected.rows)
            err = None
        except Exception as e:  # a failing answer is a failed case, not a crash
            ok, err = False, str(e)
        passed += ok
        report.append({"id": it["id"], "category": it["category"], "pass": ok, "error": err})

    acc = passed / len(items)
    (HERE / "last_run.json").write_text(json.dumps({"accuracy": acc, "results": report}, indent=2))
    print(f"accuracy: {passed}/{len(items)} = {acc:.0%}")
    for r in report:
        if not r["pass"]:
            print(f"  FAIL {r['id']} ({r['category']}): {r['error']}")
    return 0 if acc >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
