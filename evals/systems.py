"""Systems under test. Each is `answer(item) -> Outcome` (a dict):

  {"kind": "sql", "sql": ..., "verification": "verified|caveat|unverified"|None, "repairs": int}
  {"kind": "candidates", "sqls": [...]}     # refraction: several readings offered to the user
  {"kind": "clarify"}                       # asked a question / abstained
  {"kind": "error", "message": ...}

Run with:
   python evals/run.py --system systems:rules      keyword interpreter, no LLM, no judge
   python evals/run.py --system systems:pipeline   the real graph with Gemini (needs GEMINI_API_KEY)
Both drive the production graph (interpret -> refract -> compile -> execute -> verify -> repair)."""
import sys
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from unittest import mock

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent))
load_dotenv(Path(__file__).parent.parent / "apps" / "api" / ".env")

from refract.agent.graph import run_ask  # noqa: E402
from refract.agent.interpreter import RuleInterpreter, llm_available  # noqa: E402
from refract.agent.runs import Run  # noqa: E402
from refract.config import settings  # noqa: E402
from refract.data import store  # noqa: E402

DS = Path(__file__).parent / "datasets"
settings.data_dir = tempfile.mkdtemp(prefix="refract-eval-")  # isolated: never touches a dev .data dir
settings.database_url = f"sqlite:///{settings.data_dir}/eval.db"
from refract.db import migrate  # noqa: E402

migrate.upgrade()
EVAL_WS = "ws_eval"


@lru_cache
def _dataset(name: str) -> store.Dataset:
    return store.create_from_parquet(EVAL_WS, DS / f"{name}.parquet", name)


@contextmanager
def _rules_mode():
    with (mock.patch("refract.agent.graph.get_interpreter", lambda: RuleInterpreter()),
          mock.patch("refract.agent.graph.llm_available", lambda: False),
          mock.patch("refract.agent.graph.get_judge", lambda: None)):
        yield


def _outcome(run: Run, strict_llm: bool = False) -> dict:
    if strict_llm:  # a silent fallback to keyword matching would score the wrong system
        for e in run.events:
            if e.type == "step" and e.data.get("status") == "warn" and "LLM unavailable" in e.data.get("label", ""):
                return {"kind": "error", "message": e.data["label"]}
    ev = run.events[-1]
    d = ev.data
    usage = d.get("usage")  # {calls, tokens, cost_usd}: what this answer cost in model calls
    out = _terminal(ev, d)
    if usage:
        out["usage"] = usage
    return out


def _terminal(ev, d: dict) -> dict:
    if ev.type == "answer":
        return {"kind": "sql", "sql": d["sql"], "verification": d["verification"]["status"],
                "repairs": d.get("repairs", 0), "custom_sql": d.get("custom_sql", False)}
    if ev.type == "refract":
        return {"kind": "candidates", "sqls": [o["sql"] for o in d["options"]]}
    if ev.type == "clarify":
        return {"kind": "clarify"}
    return {"kind": "error", "message": d.get("message", "")}


def _drive(item: dict, strict_llm: bool = False) -> dict:
    ds = _dataset(item["dataset"])
    run = Run(id="eval", dataset_id=ds.id, question=item["question"])
    run_ask(ds, run)
    return _outcome(run, strict_llm=strict_llm)


def rules(item: dict) -> dict:
    with _rules_mode():
        return _drive(item)


def pipeline(item: dict) -> dict:
    if not llm_available():
        raise RuntimeError("systems:pipeline needs GEMINI_API_KEY (refusing to silently fall back to rules)")
    return _drive(item, strict_llm=True)
