"""Cleaning eval. Usage: uv run --project apps/api python evals/cleaning/run_cleaning.py [--system rules|pipeline]

Metrics (docs/PLAN_v2.md §6c):
  detection recall      injected issues for which a matching op (right kind, right column) was proposed
  detection precision   proposals that match an injected issue (control datasets must yield none)
  fix rate              corrupted cells restored to the clean value after applying every proposed op
                        (nulls are excluded: no op can recover missing data)
  collateral            cells that were already clean and were changed by the proposed ops
  safe precision        proposals marked 'safe' that restored data with zero collateral (target 100%)
  pipeline              the Gemini-reviewed plan (needs GEMINI_API_KEY; errors if it silently falls back)"""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

import polars as pl
from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE.parent.parent / "apps" / "api" / ".env")  # the key lives next to the API, not in evals/
sys.path.insert(0, str(HERE))

from make_dirty import KIND, variants  # noqa: E402

from refract.agent.cleaner import plan_cleaning  # noqa: E402
from refract.agent.interpreter import llm_available  # noqa: E402
from refract.config import settings  # noqa: E402
from refract.data import store  # noqa: E402
from refract.data.clean.detect import detect  # noqa: E402
from refract.data.clean.ops import parse_op, preview_chain  # noqa: E402
from refract.data.profile import profile_parquet  # noqa: E402


def propose(system: str, path: Path, name: str) -> list[dict]:
    """-> [{op, kind, safe}] for one dirty file."""
    if system == "rules":
        return [{"op": s.op, "kind": s.kind, "safe": s.safe} for s in detect(path, profile_parquet(path)).suggestions]
    if not llm_available():
        raise RuntimeError("--system pipeline needs GEMINI_API_KEY (refusing to silently score the rules)")
    ds = store.create_from_parquet("ws_eval", path, name)
    plan = plan_cleaning(ds)
    if plan.source == "rules":
        raise RuntimeError(f"LLM path fell back to rules: {plan.notes}")
    return [{"op": i.op, "kind": i.kind, "safe": i.safe} for i in plan.items]


def op_matches(op: dict, kind: str, column: str | None) -> bool:
    if kind == "duplicates":
        return op["op"] == "dedupe"
    want = {"whitespace": ("trim",), "category_variants": ("map_values",), "numeric_text": ("cast_numeric",),
            "date_text": ("parse_date",), "nulls": ("fill_null",)}[kind]
    return op["op"] in want and op.get("column") == column


def same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 1e-6
        except (TypeError, ValueError):
            return False
    return a == b


def score_variant(v: dict, system: str, td: Path) -> dict:
    path = td / f"{v['name']}.parquet"
    v["dirty"].write_parquet(path)
    t0 = time.perf_counter()
    props = propose(system, path, v["name"])
    latency = time.perf_counter() - t0
    issues = v["issues"]
    # ---- detection
    found, expected = 0, len(issues)
    for it in issues:
        kind = KIND[it["type"]]
        if any(op_matches(p["op"], kind, it["column"]) for p in props):
            found += 1
    matched = [p for p in props if any(op_matches(p["op"], KIND[it["type"]], it["column"]) for it in issues)]
    # ---- fixing: apply every proposal in order, compare with the clean data by id
    ops = [parse_op(p["op"]) for p in props]
    prev, skipped = preview_chain(path, ops, td / f"w_{v['name']}")
    out = path
    if prev:
        out = td / f"w_{v['name']}" / f"chain_{len(ops) - 1}.parquet"
        if skipped:  # last file index differs when ops were skipped
            out = max((td / f"w_{v['name']}").glob("chain_*.parquet"), key=lambda p: p.stat().st_mtime)
    cleaned = pl.read_parquet(out)
    key = v["key"]
    clean = v["clean"]
    got = {r[key]: r for r in cleaned.to_dicts()}
    corrupt: dict[str, set] = {}
    unrecoverable: dict[str, set] = {}  # missing data: filling it is an estimate, not a restoration
    for it in issues:
        if it["type"] == "duplicates":
            continue
        target = unrecoverable if it["type"] == "nulls" else corrupt
        target.setdefault(it["column"], set()).update(it["ids"])
    fixed = total = collateral = untouched = 0
    for row in clean.to_dicts():
        g = got.get(row[key])
        for col, cv in row.items():
            if row[key] in unrecoverable.get(col, ()):
                continue
            bad = row[key] in corrupt.get(col, ())
            ok = g is not None and col in g and same(g[col], cv)
            if bad:
                total += 1
                fixed += ok
            else:
                untouched += 1
                collateral += not ok
    rows_ok = cleaned.height == clean.height
    safe = [p for p in props if p["safe"]]
    return {"name": v["name"], "issues": expected, "found": found, "proposals": len(props),
            "matched_proposals": len(matched), "corrupted_cells": total, "fixed_cells": fixed,
            "clean_cells": untouched, "collateral_cells": collateral, "rows_restored": rows_ok,
            "safe_proposals": len(safe), "latency_s": round(latency, 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="rules", choices=["rules", "pipeline"])
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"], help="test = held-out variants (milestone reports only)")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as td:
        settings.data_dir = str(Path(td) / "data")
        settings.database_url = f"sqlite:///{td}/eval.db"
        from refract.db import migrate

        migrate.upgrade()
        rows = [score_variant(v, args.system, Path(td)) for v in variants(args.split)]
    tot = lambda k: sum(r[k] for r in rows)  # noqa: E731
    summary = {
        "system": args.system, "split": args.split,
        "detection_recall": round(tot("found") / max(tot("issues"), 1), 3),
        "detection_precision": round(tot("matched_proposals") / max(tot("proposals"), 1), 3),
        "fix_rate": round(tot("fixed_cells") / max(tot("corrupted_cells"), 1), 3),
        "collateral_rate": round(tot("collateral_cells") / max(tot("clean_cells"), 1), 5),
        "rows_restored": f"{sum(r['rows_restored'] for r in rows)}/{len(rows)}",
    }
    for r in rows:
        print(f"{r['name']:<28} found {r['found']}/{r['issues']}  proposals {r['proposals']} "
              f"(matched {r['matched_proposals']})  fixed {r['fixed_cells']}/{r['corrupted_cells']}  "
              f"collateral {r['collateral_cells']}  rows_ok={r['rows_restored']}")
    print(json.dumps(summary, indent=2))
    (HERE / ("last_run.json" if args.split == "dev" else f"last_run_{args.split}.json")).write_text(json.dumps({"summary": summary, "variants": rows}, indent=2))
    if args.system == "rules" and args.split == "dev" and (summary["detection_recall"] < 0.9 or summary["fix_rate"] < 0.9
                                   or summary["collateral_rate"] > 0.001):
        print("FAIL: cleaning baseline regressed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
