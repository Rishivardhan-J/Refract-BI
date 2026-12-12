"""Run a "Why?" analysis as a durable run: same event stream, persistence and resumability as an ask."""
import logging
from datetime import date
from typing import Any

from ..agent.interpreter import RuleInterpreter, get_interpreter
from ..agent.runs import Run
from ..data.compiler import CompileError
from ..data.pii import hidden_columns
from ..data.store import Dataset, parquet_path
from ..llm import ensure_budget
from ..spec import QueryIR
from .drivers import WhyError, analyse, asked_direction, strip_why
from .narrate import narrate

log = logging.getLogger(__name__)


def _ir_for(ds: Dataset, run: Run, question: str) -> tuple[QueryIR | None, list[str], str | None]:
    """Which metric (and filters) is the user asking about? Reuse the interpreter on the question minus 'why did'."""
    stripped = strip_why(question)
    if not stripped:
        return None, [], "Which measure should I explain? For example: “Why did total amount drop?”"
    try:
        interp = get_interpreter().interpret(stripped, ds.semantic)
    except Exception as e:
        run.emit("step", name="interpret", status="warn",
                 label=f"LLM unavailable ({type(e).__name__}); using keyword matching")
        interp = RuleInterpreter().interpret(stripped, ds.semantic)
    if interp.ir is None or interp.confidence < 0.4:
        names = ", ".join(m.label for m in ds.semantic.metrics[:8])
        return None, [], interp.clarification or f"I couldn't tell which measure you mean. Available: {names}"
    notes = [f"Explaining “{ds.semantic.metric(interp.ir.metrics[0]).label}”."]  # type: ignore[union-attr]
    notes += interp.assumptions[:2]
    return interp.ir, notes, None


def run_why(ds: Dataset, run: Run, ir: QueryIR | None = None, point: str | None = None,
            periods: dict[str, str] | None = None) -> None:
    """Emit steps, then exactly one terminal event: `why`, `clarify` or `error`."""
    with ensure_budget(run.workspace_id, run.id):
        _run_why(ds, run, ir, point, periods)


def _run_why(ds: Dataset, run: Run, ir: QueryIR | None, point: str | None, periods: dict[str, str] | None) -> None:
    try:
        run.emit("step", name="why", status="running", label="Working out what changed")
        notes: list[str] = []
        if ir is None:
            ir, notes, clar = _ir_for(ds, run, run.question)
            if ir is None:
                run.emit("clarify", message=clar or "Which measure should I explain?",
                         metrics=[{"name": m.name, "label": m.label} for m in ds.semantic.metrics])
                return
        explicit = None
        if periods:
            explicit = (date.fromisoformat(periods["current_start"]), date.fromisoformat(periods["current_end"]),
                        date.fromisoformat(periods["previous_start"]), date.fromisoformat(periods["previous_end"]))
        grain = ir.time_grain if ir.time_grain in ("week", "month", "quarter", "year") else None
        res = analyse(ir=ir, layer=ds.semantic, profile=ds.profile, path=parquet_path(ds.id, ds.version),
                      grain=grain, point=point, explicit=explicit,  # type: ignore[arg-type]
                      asked_direction=asked_direction(run.question))
        res.assumptions = notes
        run.emit("step", name="why", status="done", label=f"Compared {res.previous.label} with {res.current.label}")
        run.emit("step", name="narrate", status="running", label="Writing it up")
        res = narrate(res, hidden=hidden_columns(ds.profile.columns, ds.privacy))
        data: dict[str, Any] = res.model_dump()
        run.emit("why", question=run.question, dataset_version=ds.version, ir=ir.model_dump(), result=data)
    except WhyError as e:
        run.emit("clarify", message=str(e), metrics=[])
    except CompileError as e:
        run.emit("error", message=f"Could not build that comparison: {e}")
    except Exception as e:
        log.exception("why run failed")
        run.emit("error", message=f"Could not explain that change ({type(e).__name__}).")
    finally:
        if not run.done:
            run.emit("error", message="Run ended without an answer")
