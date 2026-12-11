"""Driver-analysis ("Why?") eval. Usage: uv run --project apps/api python evals/why/run_why.py [--system rules|pipeline]

Metrics:
  top-driver hit      the first driver is on one of the planted dimensions with the planted value
  drill hit           for 2-level shocks, the full planted path is recovered (either order)
  direction           the reported change has the planted sign
  reconciliation      segment changes add up to the total change (must be 100%: a failure is a bug)
  subtle shocks       planted effect < 15% of the base (the synthetic noise is about 8% a month): should be called routine, never pinned on a wrong cause
  false-driver rate   controls (no shock) where a driver was still named
  partial-period      the trailing partial month was excluded (current period = last complete month)
  narration grounded  (pipeline) the Gemini narration passed the guard (not the template fallback)
The synthetic data and the analysis were written by the same author: a regression gate, not a generalisation claim."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE.parent.parent / "apps" / "api" / ".env")
sys.path.insert(0, str(HERE))

from make_cases import Case, cases  # noqa: E402

from refract.agent.interpreter import llm_available  # noqa: E402
from refract.analysis.drivers import WhyResult, analyse  # noqa: E402
from refract.analysis.narrate import narrate  # noqa: E402
from refract.data.profile import profile_parquet  # noqa: E402
from refract.data.semantic import infer_semantic_layer  # noqa: E402
from refract.spec import QueryIR  # noqa: E402


def run_case(c: Case, narrate_llm: bool) -> tuple[WhyResult, bool]:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "orders.parquet"
        c.df.write_parquet(p)
        prof = profile_parquet(p)
        layer = infer_semantic_layer("orders", prof)
        res = analyse(ir=QueryIR(metrics=[c.metric]), layer=layer, profile=prof, path=p)
    res = narrate(res, use_llm=narrate_llm)
    return res, narrate_llm and res.narration_source != "template"


def score(c: Case, r: WhyResult) -> dict:
    out: dict = {"id": c.id, "kind": c.kind, "metric": c.metric, "split": c.split}
    top = r.drivers[0] if r.drivers else None
    planted = dict(c.planted)
    out["period_ok"] = r.current.label == c.last_complete
    out["reconciled"] = all(k.status != "fail" for k in r.verdict.checks)
    if c.kind.startswith("shock"):
        out["effect"] = c.effect
        path = ({top.dimension: top.value} | ({top.drill.dimension: top.drill.value} if top.drill else {})) if top else {}
        if c.detectable:
            out["direction_ok"] = r.direction == c.direction
            out["top_hit"] = bool(top and planted.get(top.dimension) == top.value)
            if c.kind == "shock2":
                out["drill_hit"] = path == planted
        else:  # buried in noise: the right answer is "routine" (or at least, no wrong cause)
            out["subtle_overclaim"] = bool(top and not all(planted.get(k) == v for k, v in path.items()))
            out["subtle_called_routine"] = r.routine
    if c.kind == "control":
        out["false_driver"] = bool(top and abs(r.pct or 0) >= 0.05)
        out["named_driver"] = bool(top)
    return out


def rate(rows: list[dict], key: str) -> float | None:
    vals = [r[key] for r in rows if key in r]
    return round(sum(vals) / len(vals), 3) if vals else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="rules", choices=["rules", "pipeline"])
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--min-top", type=float, default=0.0, help="fail below this top-driver hit rate")
    args = ap.parse_args()
    use_llm = args.system == "pipeline"
    if use_llm and not llm_available():
        sys.exit("pipeline needs GEMINI_API_KEY (refusing to silently fall back to the template narrator)")

    rows, grounded = [], []
    for c in cases():
        if args.split != "all" and c.split != args.split:
            continue
        r, g = run_case(c, use_llm)
        rows.append(score(c, r))
        if use_llm:
            grounded.append(g)
    metrics = {
        "cases": len(rows),
        "top_driver_hit": rate(rows, "top_hit"),
        "drill_hit": rate(rows, "drill_hit"),
        "direction_ok": rate(rows, "direction_ok"),
        "reconciliation": rate(rows, "reconciled"),
        "period_ok": rate(rows, "period_ok"),
        "detectable_shocks": sum("top_hit" in r for r in rows),
        "subtle_shocks": sum("subtle_overclaim" in r for r in rows),
        "subtle_called_routine": rate(rows, "subtle_called_routine"),
        "subtle_overclaim_rate": rate(rows, "subtle_overclaim"),
        "false_driver_rate": rate(rows, "false_driver"),
        "controls_naming_any_driver": rate(rows, "named_driver"),
        **({"narration_grounded": round(sum(grounded) / len(grounded), 3)} if grounded else {}),
    }
    (HERE / "last_run.json").write_text(json.dumps({"system": args.system, "split": args.split, "metrics": metrics,
                                                    "results": rows}, indent=2))
    print(f"[why / {args.system} / {args.split}]")
    for k, v in metrics.items():
        print(f"  {k}: {v}")
    for r in rows:
        bad = [k for k in ("top_hit", "drill_hit", "direction_ok", "period_ok", "reconciled") if r.get(k) is False]
        bad += [k for k in ("subtle_overclaim", "false_driver") if r.get(k)]
        if bad:
            print(f"  MISS {r['id']} ({r['kind']}, {r['metric']}): {', '.join(bad)}")
    ok = metrics["reconciliation"] == 1.0 and metrics["period_ok"] == 1.0 and (metrics["top_driver_hit"] or 0) >= args.min_top
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
