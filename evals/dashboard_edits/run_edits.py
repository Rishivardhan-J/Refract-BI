"""Chat-edit eval: does "make chart 2 a line" / "only 2025" do the right thing to a dashboard?

Outcome-based, like the other evals: each plan is applied to a real board with the real patch engine and the
*resulting spec* is checked (marks, titles, filters, tiles, grains), not the patch text. Refusals are scored too:
an instruction that cannot be honoured must be declined, not guessed at.

    uv run --project apps/api python evals/dashboard_edits/run_edits.py --system rules|pipeline [--split dev|test|all]

`rules` is the keyword fallback (no LLM). `pipeline` is the Gemini path and errors if the key is missing or the call
fails, instead of silently falling back. Metrics: accuracy overall and per category, plus the *invalid-plan rate*
(plans the model produced that the patch engine rejected: these never reach the user, but they are wasted turns).
The held-out `test` split is for milestone reports only."""
import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))  # evals/systems.py sets up an isolated data dir + database on import

import systems  # noqa: E402,F401  (side effects: temp data dir, sqlite, migrations)
from refract.agent.interpreter import llm_available  # noqa: E402
from refract.config import settings  # noqa: E402
from refract.dashboards.edit import plan_edit  # noqa: E402
from refract.spec import DashboardSpec, QueryIR, TileSpec  # noqa: E402
from refract.spec.patch import AddFilter, AddTile, PatchError, apply_patches, parse_patches, rechart  # noqa: E402

_BOARDS: dict[str, tuple[DashboardSpec, object]] = {}


def board(name: str, defs: dict):
    if name not in _BOARDS:
        d = defs[name]
        ds = systems._dataset(d["dataset"])
        layer = ds.semantic
        ops: list = []
        for t in d["tiles"]:
            ir = QueryIR(metrics=t["metrics"], dimensions=t["dims"], time_grain=t.get("grain"))
            tile = TileSpec(id=t["id"], query=ir, chart=rechart(ir, layer, t["mark"], t["id"]))
            ops.append(AddTile(tile=tile))
        ops += [AddFilter(filter=f) for f in d.get("filters", [])]
        _BOARDS[name] = (apply_patches(DashboardSpec(title="Board"), ops, layer), layer)
    return _BOARDS[name]


def check(expect: dict, before: DashboardSpec, after: DashboardSpec) -> list[str]:
    """Reasons the resulting spec does not match; empty means pass."""
    bad: list[str] = []
    for n, mark in expect.get("marks", {}).items():
        got = after.tiles[int(n) - 1].chart.mark if int(n) <= len(after.tiles) else None
        if got != mark:
            bad.append(f"chart {n} is {got}, wanted {mark}")
    for n, title in expect.get("titles", {}).items():
        got = after.tiles[int(n) - 1].chart.title if int(n) <= len(after.tiles) else None
        if (got or "").strip().lower() != title.lower():
            bad.append(f"chart {n} title {got!r}, wanted {title!r}")
    for n, g in expect.get("grains", {}).items():
        got = after.tiles[int(n) - 1].query.time_grain if int(n) <= len(after.tiles) else None
        if got != g:
            bad.append(f"chart {n} grain {got}, wanted {g}")
    if "title" in expect and after.title.strip().lower() != expect["title"].lower():
        bad.append(f"dashboard title {after.title!r}")
    if "tiles" in expect and [t.id for t in after.tiles] != expect["tiles"]:
        bad.append(f"tiles {[t.id for t in after.tiles]}, wanted {expect['tiles']}")
    if "filters" in expect:
        got = [{"field": f.field, "default": sorted(f.default) if isinstance(f.default, list) and f.type == "multiselect"
                else f.default} for f in after.filters]
        want = [{"field": f["field"], "default": sorted(f["default"]) if f["field"] not in ("order_date", "ship_date")
                 else f["default"]} for f in expect["filters"]]
        if got != want:
            bad.append(f"filters {got}, wanted {want}")
    return bad


def score(item: dict, defs: dict, strict: bool) -> dict:
    spec, layer = board(item["board"], defs)
    t0 = time.perf_counter()
    try:
        plan = plan_edit(item["instruction"], spec, layer, strict=strict)
    except Exception as e:  # strict pipeline: an LLM failure is a failure, not a fallback
        return {"ok": False, "why": [f"LLM error: {type(e).__name__}: {str(e)[:140]}"], "kind": "error", "invalid": False,
                "latency": time.perf_counter() - t0}
    latency = time.perf_counter() - t0
    exp, invalid = item["expect"], False
    if exp.get("refuse"):
        ok = plan.kind == "unknown"
        return {"ok": ok, "why": [] if ok else [f"should have refused but produced {plan.kind}: {plan.description}"],
                "kind": plan.kind, "invalid": False, "latency": latency}
    if "ask" in exp:
        q = (plan.question or "").lower()
        ok = plan.kind == "ask" and all(w in q for w in exp["ask"])
        return {"ok": ok, "why": [] if ok else [f"wanted an ask about {exp['ask']}, got {plan.kind} {q!r}"],
                "kind": plan.kind, "invalid": False, "latency": latency}
    if plan.kind != "patch":
        return {"ok": False, "why": [f"wanted a change, got {plan.kind}: {plan.description}"], "kind": plan.kind,
                "invalid": False, "latency": latency}
    try:
        after = apply_patches(spec, parse_patches(plan.ops), layer)
    except PatchError as e:
        return {"ok": False, "why": [f"plan rejected by the patch engine: {e}"], "kind": "patch", "invalid": True,
                "latency": latency}
    bad = check(exp, spec, after)
    return {"ok": not bad, "why": bad, "kind": "patch", "invalid": invalid, "latency": latency}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", choices=["rules", "pipeline"], default="rules")
    ap.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    ap.add_argument("--min-accuracy", type=float, default=None)
    args = ap.parse_args()
    data = json.loads((HERE / "cases.json").read_text())
    items = [c for c in data["cases"] if args.split in ("all", c["split"])]
    if args.system == "rules":
        settings.llm_enabled = False
    elif not llm_available():
        print("systems pipeline needs GEMINI_API_KEY (refusing to silently fall back to rules)", file=sys.stderr)
        return 2
    rows = []
    for it in items:
        r = score(it, data["boards"], strict=args.system == "pipeline") | {"id": it["id"], "cat": it["category"],
                                                                           "text": it["instruction"]}
        rows.append(r)
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {it['id']}  [{it['category']}]  {it['instruction']!r}"
              + ("" if r["ok"] else "\n        " + "; ".join(r["why"])))
    by = defaultdict(list)
    for r in rows:
        by[r["cat"]].append(r["ok"])
    acc = sum(r["ok"] for r in rows) / max(len(rows), 1)
    lat = sorted(r["latency"] for r in rows)
    summary = {"system": args.system, "split": args.split, "n": len(rows), "accuracy": round(acc, 3),
               "invalid_plan_rate": round(sum(r["invalid"] for r in rows) / max(len(rows), 1), 3),
               "by_category": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by.items())},
               "p50_latency_s": round(lat[len(lat) // 2], 2) if lat else 0, "model": settings.llm_model if args.system == "pipeline" else "rules"}
    print(json.dumps(summary, indent=2))
    if args.min_accuracy is not None and acc < args.min_accuracy:
        print(f"accuracy {acc:.3f} is below the gate {args.min_accuracy}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
