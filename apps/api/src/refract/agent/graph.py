"""Ask pipeline as a LangGraph graph: interpret -> compile -> execute -> chart.
Deterministic nodes do the heavy lifting; only `interpret` may call an LLM."""
import time
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from ..data.charts import choose_chart
from ..data.compiler import Compiled, CompileError, compile_ir
from ..data.store import Dataset, parquet_path
from ..sandbox.executor import QueryTimeout, run_query
from ..sandbox.validator import SQLValidationError
from ..spec import ChartSpec
from .interpreter import Interpretation, RuleInterpreter, get_interpreter
from .runs import Run


class State(TypedDict, total=False):
    question: str
    interp: Interpretation
    compiled: Compiled
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    chart: ChartSpec
    timings: dict[str, float]
    error: str


def build_graph(ds: Dataset, run: Run):
    layer = ds.semantic
    path: Path = parquet_path(ds.id, ds.version)

    def timed(name: str, state: State, t0: float) -> dict[str, float]:
        t = dict(state.get("timings", {}))
        t[name] = round((time.perf_counter() - t0) * 1000, 1)
        return t

    def interpret(state: State) -> State:
        t0 = time.perf_counter()
        run.emit("step", name="interpret", status="running", label="Understanding your question")
        try:
            interp = get_interpreter().interpret(state["question"], layer)
        except Exception as e:  # degrade: LLM failure -> deterministic rules
            run.emit("step", name="interpret", status="warn",
                     label=f"LLM unavailable ({type(e).__name__}); using keyword matching")
            interp = RuleInterpreter().interpret(state["question"], layer)
        run.emit("step", name="interpret", status="done", label="Understood", source=interp.source,
                 confidence=interp.confidence)
        return {"interp": interp, "timings": timed("interpret", state, t0)}

    def route_after_interpret(state: State) -> str:
        i = state["interp"]
        return "compile" if i.ir is not None and i.confidence >= 0.4 else "clarify"

    def clarify(state: State) -> State:
        i = state["interp"]
        run.emit("clarify", message=i.clarification or "Could you rephrase that?",
                 metrics=[{"name": m.name, "label": m.label} for m in layer.metrics],
                 timings=state.get("timings", {}))
        return {}

    def compile_(state: State) -> State:
        t0 = time.perf_counter()
        run.emit("step", name="compile", status="running", label="Building the query")
        try:
            c = compile_ir(state["interp"].ir, layer)  # type: ignore[arg-type]
        except CompileError as e:
            run.emit("error", message=f"Could not build that query: {e}")
            return {"error": str(e)}
        run.emit("step", name="compile", status="done", label="Query built", sql=c.sql)
        return {"compiled": c, "timings": timed("compile", state, t0)}

    def execute(state: State) -> State:
        t0 = time.perf_counter()
        run.emit("step", name="execute", status="running", label="Running it on your data")
        try:
            r = run_query(state["compiled"].sql, {layer.table: path})
        except (SQLValidationError, QueryTimeout, Exception) as e:
            run.emit("error", message=f"Query failed: {e}")
            return {"error": str(e)}
        run.emit("step", name="execute", status="done", label=f"{len(r.rows)} rows")
        return {"columns": r.columns, "rows": [list(x) for x in r.rows], "truncated": r.truncated,
                "timings": timed("execute", state, t0)}

    def chart(state: State) -> State:
        i = state["interp"]
        spec = choose_chart(i.ir, layer, len(state["rows"]), i.mark_hint)  # type: ignore[arg-type]
        timings = state.get("timings", {})
        run.emit(
            "answer",
            question=state["question"],
            title=spec.title,
            chart=spec.model_dump(exclude_none=True),
            ir=i.ir.model_dump(),  # type: ignore[union-attr]
            sql=state["compiled"].sql,
            explanation=state["compiled"].explanation,
            assumptions=i.assumptions,
            confidence=i.confidence,
            source=i.source,
            columns=state["columns"],
            rows=state["rows"],
            truncated=state["truncated"],
            timings=timings,
            verification={"status": "unverified", "reason": "Automatic verification arrives in P2."},
        )
        return {"chart": spec}

    def ok(state: State) -> str:
        return END if state.get("error") else "next"

    g = StateGraph(State)
    g.add_node("interpret", interpret)
    g.add_node("clarify", clarify)
    g.add_node("compile", compile_)
    g.add_node("execute", execute)
    g.add_node("chart", chart)
    g.add_edge(START, "interpret")
    g.add_conditional_edges("interpret", route_after_interpret, {"compile": "compile", "clarify": "clarify"})
    g.add_edge("clarify", END)
    g.add_conditional_edges("compile", ok, {END: END, "next": "execute"})
    g.add_conditional_edges("execute", ok, {END: END, "next": "chart"})
    g.add_edge("chart", END)
    return g.compile()


def run_ask(ds: Dataset, run: Run) -> None:
    """Execute the graph, guaranteeing the run always terminates with a terminal event."""
    try:
        build_graph(ds, run).invoke({"question": run.question})
    except Exception as e:
        run.emit("error", message=f"Unexpected error: {type(e).__name__}")
    finally:
        if not run.done:
            run.emit("error", message="Run ended without an answer")
