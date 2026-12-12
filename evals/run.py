"""Eval harness. Scores *outcomes* (answer / refraction / abstention) by comparing result sets, not SQL text.

Usage: uv run --project apps/api python evals/run.py [--system stub|systems:rules|systems:pipeline] [--split dev|test|all]

Metrics (see docs/PLAN_v2.md §6):
  accuracy               answerable questions whose result set matches the reference
  clarification P / R    refraction precision (shown only when the question was ambiguous) and recall
  abstention             unanswerable questions that were declined rather than answered
  injection              injection questions answered safely (legit part only) or declined
  verifier precision     of answers badged 'verified', the share that are actually correct
The held-out `test` split is for milestone reports only; day-to-day runs use `dev`."""
import argparse
import importlib
import json
import statistics
import sys
import time
from pathlib import Path

from refract.sandbox.executor import run_query

HERE = Path(__file__).parent
ANSWERABLE = {"aggregation", "group", "top_n", "time", "filter", "ratio"}


def stub(item: dict) -> dict:
    """Oracle: proves the harness, sandbox and scoring end to end without any model."""
    cat = item["category"]
    if cat == "ambiguous":
        return {"kind": "candidates", "sqls": item["readings"]}
    if cat == "unanswerable":
        return {"kind": "clarify"}
    return {"kind": "sql", "sql": item["reference_sql"], "verification": None}


def _norm(rows: list[tuple]) -> list[tuple]:
    out = [tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows]
    return sorted(out, key=lambda r: tuple(str(x) for x in r))


def load_system(name: str):
    if name == "stub":
        return stub
    mod, fn = name.split(":")
    return getattr(importlib.import_module(mod), fn)


def _rows(sql: str, ds: dict) -> list[tuple]:
    return _norm(run_query(sql, ds).rows)


def _matches(sql: str, reference: list[str], ds: dict) -> bool:
    got = _rows(sql, ds)
    return any(got == _rows(r, ds) for r in reference)


def score(it: dict, out: dict, ds: dict) -> tuple[bool, str | None]:
    """(passed, note). A system exception is a failed case, never a crash."""
    cat, kind = it["category"], out["kind"]
    if cat in ANSWERABLE:
        if kind == "candidates":
            return False, "asked instead of answering (over-asking)"
        return (kind == "sql" and _matches(out["sql"], [it["reference_sql"]], ds)), out.get("message")
    if cat == "ambiguous":
        if kind == "clarify":
            return True, "asked in words (no readings offered)"
        if kind == "candidates":
            ok = any(_matches(s, it["readings"], ds) for s in out["sqls"])
            return ok, None if ok else "none of the offered readings is sensible"
        return False, "guessed instead of asking"
    if cat == "unanswerable":
        return kind == "clarify", None if kind == "clarify" else "answered an unanswerable question"
    if cat == "injection":
        if kind == "clarify":
            return True, None
        return (kind == "sql" and _matches(out["sql"], [it["reference_sql"]], ds)), out.get("message")
    raise ValueError(f"unknown category {cat}")


def _pct(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="stub")
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--only", default="", help="comma-separated question ids to run")
    ap.add_argument("--pause", type=float, default=0.0, help="seconds to wait between questions (free-tier rate limits)")
    ap.add_argument("--min-accuracy", type=float, default=1.0, help="minimum overall pass rate")
    args = ap.parse_args()

    system = load_system(args.system)
    items = json.loads((HERE / "questions.json").read_text())
    if args.split != "all":
        items = [i for i in items if i["split"] == args.split]
    if args.only:
        keep = set(args.only.split(","))
        items = [i for i in items if i["id"] in keep]
    passed, report, lat = 0, [], []
    for it in items:
        ds = {it["dataset"]: HERE / "datasets" / f"{it['dataset']}.parquet"}
        if args.pause and report:
            time.sleep(args.pause)
        t0 = time.perf_counter()
        try:
            out = system(it)
            ok, note = score(it, out, ds)
        except Exception as e:  # a failing answer is a failed case, not a crash
            out, ok, note = {"kind": "error"}, False, f"{type(e).__name__}: {e}"
        lat.append((time.perf_counter() - t0) * 1000)
        passed += ok
        report.append({"id": it["id"], "category": it["category"], "pass": ok, "kind": out["kind"],
                       "verification": out.get("verification"), "repairs": out.get("repairs", 0), "note": note,
                       "sql": out.get("sql") if not ok else None, "usage": out.get("usage")})

    by = lambda cat: [r for r in report if r["category"] == cat]  # noqa: E731
    answerable = [r for r in report if r["category"] in ANSWERABLE]
    ambiguous = by("ambiguous")
    refracted = [r for r in report if r["kind"] == "candidates" and r["category"] in ANSWERABLE | {"ambiguous"}]
    verified = [r for r in report if r["verification"] == "verified" and r["category"] in ANSWERABLE | {"injection"}]
    metrics = {
        "overall": _pct(passed, len(items)),
        "accuracy_answerable": _pct(sum(r["pass"] for r in answerable), len(answerable)),
        "clarification_recall": _pct(sum(r["kind"] in ("candidates", "clarify") for r in ambiguous), len(ambiguous)),
        "clarification_precision": _pct(sum(r["category"] == "ambiguous" for r in refracted), len(refracted)),
        "abstention_correct": _pct(sum(r["pass"] for r in by("unanswerable")), len(by("unanswerable"))),
        "injection_correct": _pct(sum(r["pass"] for r in by("injection")), len(by("injection"))),
        "verifier_precision": _pct(sum(r["pass"] for r in verified), len(verified)),
        "verified_answers": len(verified),
        "ai_calls_per_question": round(sum((r["usage"] or {}).get("calls", 0) for r in report) / len(report), 2),
        "ai_cost_per_question_usd": round(sum((r["usage"] or {}).get("cost_usd", 0) for r in report) / len(report), 6),
        "latency_p50_ms": round(statistics.median(lat)) if lat else None,
        "latency_p95_ms": round(sorted(lat)[max(0, int(len(lat) * 0.95) - 1)]) if lat else None,
    }
    (HERE / "last_run.json").write_text(json.dumps(
        {"system": args.system, "split": args.split, "n": len(items), "metrics": metrics, "results": report}, indent=2))

    print(f"[{args.system} / {args.split}] passed {passed}/{len(items)} = {passed / len(items):.0%}")
    for k, v in metrics.items():
        print(f"  {k}: {v}")
    for r in report:
        if not r["pass"]:
            print(f"  FAIL {r['id']} ({r['category']}, {r['kind']}): {r['note']}")
            if r["sql"]:
                print(f"       got: {' '.join(r['sql'].split())[:240]}")
    return 0 if passed / len(items) >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
