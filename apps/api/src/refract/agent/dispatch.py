"""Start (and re-start) runs. Every run is created with the request needed to re-run it after a crash."""
from typing import Any

from ..analysis.run import run_why
from ..data import store
from ..spec import QueryIR
from . import runs
from .graph import run_ask
from .interpreter import Interpretation


def start_ask(ds: store.Dataset, run: runs.Run, seeded: Interpretation | None = None) -> None:
    runs.submit(run, run_ask, ds, run, seeded)


def start_why(ds: store.Dataset, run: runs.Run, ir: QueryIR | None, point: str | None,
              periods: dict[str, str] | None) -> None:
    runs.submit(run, run_why, ds, run, ir, point, periods)


def ask_request(seeded: Interpretation | None) -> dict[str, Any]:
    return {"seeded": seeded.model_dump(mode="json") if seeded else None}


def why_request(ir: QueryIR | None, point: str | None, periods: dict[str, str] | None) -> dict[str, Any]:
    return {"ir": ir.model_dump(mode="json") if ir else None, "point": point, "periods": periods}


def resume(run: runs.Run) -> None:
    """Re-run a run whose worker died. The events it already emitted are kept; the client sees a 'resuming' step."""
    ds = store.get(run.workspace_id, run.dataset_id)
    if ds is None:
        run.emit("error", message="The dataset for this run no longer exists.")
        return
    req = run.request or {}
    run.emit("step", name="resume", status="running", label="Resuming after an interruption")
    if run.kind == "why":
        ir = QueryIR.model_validate(req["ir"]) if req.get("ir") else None
        start_why(ds, run, ir, req.get("point"), req.get("periods"))
    else:
        seeded = Interpretation.model_validate(req["seeded"]) if req.get("seeded") else None
        start_ask(ds, run, seeded)


runs.set_resumer(resume)
