"""Load test with the standard library + httpx: N concurrent users each ask a mix of questions against one big dataset
and stream to the terminal event. Reports time-to-first-chart p50/p95 and error counts.

    uv run --project ../../apps/api python run_load.py --api http://127.0.0.1:8000 --csv big_sales.csv --users 20 --rounds 6

Run the API in keyword mode for a pure engine measurement, or with a Gemini key to include model latency."""
import argparse
import json
import statistics
import threading
import time
from pathlib import Path

import httpx

QUESTIONS = [
    "total amount by region", "total amount by month", "how many orders by channel", "average amount by product",
    "top 5 products by total amount", "total quantity by region and channel", "total amount by year",
    "why did total amount change",
]


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else float("nan")


def ask(client: httpx.Client, ds: str, q: str) -> tuple[float, str]:
    t0 = time.perf_counter()
    r = client.post(f"/api/datasets/{ds}/ask", json={"question": q})
    if r.status_code != 202:
        return time.perf_counter() - t0, f"http{r.status_code}"
    run_id = r.json()["run_id"]
    kind = "none"
    with client.stream("GET", f"/api/runs/{run_id}/events", timeout=60) as s:
        et = None
        for line in s.iter_lines():
            if line.startswith("event:"):
                et = line.split(":", 1)[1].strip()
                if et in ("answer", "why", "clarify", "refract", "error"):
                    kind = et
                    break
    return time.perf_counter() - t0, kind


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--csv", default=str(Path(__file__).parent / "big_sales.csv"))
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--rounds", type=int, default=6)
    a = ap.parse_args()
    with httpx.Client(base_url=a.api, timeout=300) as c:
        t0 = time.perf_counter()
        r = c.post("/api/datasets", files={"file": (Path(a.csv).name, open(a.csv, "rb"), "text/csv")})
        r.raise_for_status()
        ds = r.json()
        print(f"upload+profile: {time.perf_counter() - t0:.1f}s ({ds['profile']['row_count']:,} rows)")
        ds_id = ds["id"]
        t0 = time.perf_counter()
        ask(c, ds_id, QUESTIONS[0])
        print(f"first question (cold): {time.perf_counter() - t0:.2f}s")

    lat: list[float] = []
    kinds: dict[str, int] = {}
    lock = threading.Lock()

    def user(i: int) -> None:
        with httpx.Client(base_url=a.api, timeout=120) as c:
            for k in range(a.rounds):
                dt, kind = ask(c, ds_id, QUESTIONS[(i + k) % len(QUESTIONS)])
                with lock:
                    lat.append(dt)
                    kinds[kind] = kinds.get(kind, 0) + 1
                time.sleep(0.2)

    t0 = time.perf_counter()
    ts = [threading.Thread(target=user, args=(i,)) for i in range(a.users)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    wall = time.perf_counter() - t0
    out = {"users": a.users, "requests": len(lat), "wall_s": round(wall, 1), "p50_s": round(statistics.median(lat), 2),
           "p95_s": round(pct(lat, 0.95), 2), "max_s": round(max(lat), 2), "outcomes": kinds}
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
