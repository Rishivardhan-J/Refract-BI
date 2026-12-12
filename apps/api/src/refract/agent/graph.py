"""Ask pipeline as a LangGraph graph.

  interpret -> (clarify | refract | compile) -> execute -> verify -> chart
                                  \\__ repair (max 2) <__ on compile/execute/verify failure

Deterministic nodes do the heavy lifting; only `interpret`, `repair` and the verifier's judge call an LLM."""
import logging
import time
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from ..analysis.drivers import is_why_question
from ..analysis.run import run_why
from ..data.charts import choose_chart, choose_generic_chart
from ..data.compiler import Compiled, CompileError, compile_ir
from ..data.pii import hidden_columns
from ..data.store import Dataset, parquet_path
from ..llm import ensure_budget
from ..sandbox.executor import run_query
from ..spec import ChartSpec
from .interpreter import Interpretation, RuleInterpreter, get_interpreter, llm_available
from .runs import Run
from .verify import GeminiJudge, Judge, Verdict, is_empty_result, verify

log = logging.getLogger(__name__)
MAX_REPAIRS = 2
PREVIEW_ROWS = 24
CUSTOM_EXPLANATION = "Custom SQL written by the model (not built from your metric definitions)."


def get_judge() -> Judge | None:
    return GeminiJudge() if llm_available() else None


class State(TypedDict, total=False):
    question: str
    interp: Interpretation
    compiled: Compiled
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    chart: ChartSpec
    verdict: Verdict
    timings: dict[str, float]
    error: str
    attempts: int
    giveup: bool
    refracted: bool


def build_graph(ds: Dataset, run: Run):
    layer = ds.semantic
    path: Path = parquet_path(ds.id, ds.version)

    def timed(name: str, state: State, t0: float) -> dict[str, float]:
        t = dict(state.get("timings", {}))
        t[name] = round((time.perf_counter() - t0) * 1000, 1)
        return t

    # ------------------------------ interpret / route ------------------------------
    def interpret(state: State) -> State:
        t0 = time.perf_counter()
        run.emit("step", name="interpret", status="running", label="Understanding your question")
        hit = layer.lookup(state["question"])
        if hit is not None:  # the user already resolved this question; don't ask again
            interp = Interpretation(ir=hit.ir, mark_hint=hit.mark_hint, confidence=1.0, source="remembered",
                                    assumptions=["Using the interpretation you chose earlier."])
        else:
            try:
                interp = get_interpreter().interpret(state["question"], layer)
            except Exception as e:  # degrade: LLM failure -> deterministic rules
                run.emit("step", name="interpret", status="warn",
                         label=f"LLM unavailable ({type(e).__name__}); using keyword matching")
                interp = RuleInterpreter().interpret(state["question"], layer)
        run.emit("step", name="interpret", status="done", label="Understood", source=interp.source,
                 confidence=interp.confidence)
        return {"interp": interp, "timings": timed("interpret", state, t0)}

    def entry(state: State) -> str:
        return "compile" if "interp" in state else "interpret"  # a chosen refraction arrives pre-interpreted

    def route_after_interpret(state: State) -> str:
        i = state["interp"]
        if (i.ir is None and not i.custom_sql) or i.confidence < 0.4:
            return "clarify"
        return "refract" if i.needs_refraction() else "compile"

    def clarify(state: State) -> State:
        i = state["interp"]
        run.emit("clarify", message=i.clarification or "Could you rephrase that?",
                 metrics=[{"name": m.name, "label": m.label} for m in layer.metrics],
                 timings=state.get("timings", {}))
        return {}

    # ------------------------------ refraction ------------------------------
    def refract(state: State) -> State:
        """Run each distinct reading as a small preview and let the user choose."""
        t0 = time.perf_counter()
        i = state["interp"]
        run.emit("step", name="refract", status="running", label="Your question has more than one reading")
        options: list[dict[str, Any]] = []
        for cand in i.candidates():
            try:
                preview_ir = cand.ir.model_copy(update={"limit": min(cand.ir.limit, PREVIEW_ROWS)})
                c = compile_ir(preview_ir, layer)
                r = run_query(c.sql, {layer.table: path})
                spec = choose_chart(preview_ir, layer, len(r.rows), cand.mark_hint)
            except Exception as e:  # an unrunnable reading is dropped, not fatal
                log.warning("refraction candidate %r dropped: %s", cand.label, e)
                continue
            options.append({"label": cand.label, "ir": cand.ir.model_dump(), "mark_hint": cand.mark_hint,
                            "assumptions": cand.assumptions, "chart": spec.model_dump(exclude_none=True),
                            "columns": r.columns, "rows": [list(x) for x in r.rows],
                            "explanation": c.explanation, "sql": c.sql})
        if len(options) < 2:  # nothing to compare: carry on with the primary reading
            run.emit("step", name="refract", status="done", label="Using the best reading")
            return {"refracted": False}
        run.candidates = [{k: o[k] for k in ("label", "ir", "mark_hint", "assumptions")} for o in options]
        run.ambiguous_term = i.ambiguous_term
        run.emit("refract", question=state["question"], term=i.ambiguous_term, options=options,
                 source=i.source, timings=timed("refract", state, t0))
        return {"refracted": True}

    # ------------------------------ compile / execute / verify ------------------------------
    def compile_(state: State) -> State:
        t0 = time.perf_counter()
        i = state["interp"]
        run.emit("step", name="compile", status="running", label="Building the query")
        if i.custom_sql:
            c = Compiled(sql=i.custom_sql, columns=[], explanation=[CUSTOM_EXPLANATION])
        else:
            try:
                c = compile_ir(i.ir, layer)  # type: ignore[arg-type]
            except CompileError as e:
                return {"error": f"Could not build that query: {e}"}
        run.emit("step", name="compile", status="done", label="Query built", sql=c.sql)
        return {"compiled": c, "error": "", "timings": timed("compile", state, t0)}

    def execute(state: State) -> State:
        t0 = time.perf_counter()
        run.emit("step", name="execute", status="running", label="Running it on your data")
        try:
            r = run_query(state["compiled"].sql, {layer.table: path})
        except Exception as e:
            return {"error": f"Query failed: {e}"}
        run.emit("step", name="execute", status="done", label=f"{len(r.rows)} rows")
        return {"columns": r.columns, "rows": [list(x) for x in r.rows], "truncated": r.truncated,
                "error": "", "timings": timed("execute", state, t0)}

    def verify_(state: State) -> State:
        t0 = time.perf_counter()
        i = state["interp"]
        run.emit("step", name="verify", status="running", label="Checking the numbers")
        try:
            v = verify(question=state["question"], ir=None if i.custom_sql else i.ir, layer=layer,
                       profile=ds.profile, path=path, columns=state["columns"], rows=state["rows"],
                       truncated=state["truncated"], explanation=state["compiled"].explanation,
                       judge=get_judge(), hidden=sorted(hidden_columns(ds.profile.columns, ds.privacy)))
        except Exception as e:
            v = Verdict(status="unverified", reason=f"Verification could not run ({type(e).__name__}).")
        run.emit("step", name="verify", status="done", label=f"Verification: {v.status}")
        return {"verdict": v, "timings": timed("verify", state, t0)}

    def repairable(state: State) -> str | None:
        """Why the current attempt should be retried, or None."""
        if state.get("error"):
            return state["error"]
        v, i = state.get("verdict"), state["interp"]
        if v is None:
            return None
        if v.failed:
            return f"Verification failed: {v.reason}"
        if i.ir is not None and i.ir.filters and is_empty_result(i.ir, layer, state["columns"], state["rows"]):
            return ("The query returned no rows. Check that filter values match the example values' spelling "
                    "and that the filters are not contradictory.")
        return None

    def can_repair(state: State) -> bool:
        i = state["interp"]
        return (state.get("attempts", 0) < MAX_REPAIRS and i.source not in ("rules", "remembered")
                and not i.source.startswith("you chose") and llm_available())

    def after_compile_or_execute(state: State) -> str:
        return "repair" if state.get("error") else "next"

    def after_verify(state: State) -> str:
        return "repair" if repairable(state) and can_repair(state) else "chart"

    def repair(state: State) -> State:
        n = state.get("attempts", 0)
        why = repairable(state) or "unknown failure"
        if not can_repair(state):
            run.emit("error", message=why)
            return {"giveup": True}
        step = f"repair{n + 1}"
        run.emit("step", name=step, status="running", label=f"Fixing the query (attempt {n + 1} of {MAX_REPAIRS})")
        try:
            new = get_interpreter().interpret(state["question"], layer, feedback=why)
        except Exception as e:
            run.emit("error", message=f"{why} (repair failed: {type(e).__name__})")
            return {"giveup": True}
        if new.ir is None and not new.custom_sql:
            run.emit("error", message=why)
            return {"giveup": True}
        new.ambiguity = 0.0  # a repaired reading is never re-refracted
        run.emit("step", name=step, status="done", label="Revised the query")
        return {"interp": new, "attempts": n + 1, "error": "", "giveup": False, "verdict": None}  # type: ignore[typeddict-item]

    # ------------------------------ answer ------------------------------
    def chart(state: State) -> State:
        i, v = state["interp"], state["verdict"]
        custom = bool(i.custom_sql)
        spec = (choose_generic_chart(state["columns"], state["rows"]) if custom
                else choose_chart(i.ir, layer, len(state["rows"]), i.mark_hint))  # type: ignore[arg-type]
        run.emit(
            "answer",
            question=state["question"],
            title=spec.title,
            chart=spec.model_dump(exclude_none=True),
            ir=None if custom else i.ir.model_dump(),  # type: ignore[union-attr]
            custom_sql=custom,
            dataset_version=ds.version,
            sql=state["compiled"].sql,
            explanation=state["compiled"].explanation,
            assumptions=i.assumptions,
            confidence=i.confidence,
            source=i.source,
            columns=state["columns"],
            rows=state["rows"],
            truncated=state["truncated"],
            timings=state.get("timings", {}),
            verification=v.model_dump(),
            repairs=state.get("attempts", 0),
        )
        return {"chart": spec}

    g = StateGraph(State)
    for name, fn in [("interpret", interpret), ("clarify", clarify), ("refract", refract), ("compile", compile_),
                     ("execute", execute), ("verify", verify_), ("repair", repair), ("chart", chart)]:
        g.add_node(name, fn)
    g.add_conditional_edges(START, entry, {"compile": "compile", "interpret": "interpret"})
    g.add_conditional_edges("interpret", route_after_interpret,
                            {"compile": "compile", "refract": "refract", "clarify": "clarify"})
    g.add_edge("clarify", END)
    g.add_conditional_edges("refract", lambda s: END if s.get("refracted") else "compile",
                            {END: END, "compile": "compile"})
    g.add_conditional_edges("compile", after_compile_or_execute, {"repair": "repair", "next": "execute"})
    g.add_conditional_edges("execute", after_compile_or_execute, {"repair": "repair", "next": "verify"})
    g.add_conditional_edges("verify", after_verify, {"repair": "repair", "chart": "chart"})
    g.add_conditional_edges("repair", lambda s: END if s.get("giveup") else "compile",
                            {END: END, "compile": "compile"})
    g.add_edge("chart", END)
    return g.compile()


def run_ask(ds: Dataset, run: Run, seeded: Interpretation | None = None) -> None:
    """Execute the graph, guaranteeing the run always terminates with a terminal event.
    `seeded` skips interpretation (used when the user picked one reading in the refraction view)."""
    try:
        with ensure_budget(run.workspace_id, run.id):
            if seeded is None and is_why_question(run.question):  # "why did revenue drop?" -> driver analysis
                run_why(ds, run)
                return
            init: State = {"question": run.question}
            if seeded is not None:
                init["interp"] = seeded
            build_graph(ds, run).invoke(init)
    except Exception as e:
        run.emit("error", message=f"Unexpected error: {type(e).__name__}")
    finally:
        if not run.done:
            run.emit("error", message="Run ended without an answer")
