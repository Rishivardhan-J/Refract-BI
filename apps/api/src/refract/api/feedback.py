"""Feedback routes (authenticated, workspace-scoped)."""
import asyncio

from fastapi import APIRouter, HTTPException

from ..feedback import store as fb
from . import limits
from .auth import Principal

router = APIRouter()


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except fb.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except fb.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except fb.FeedbackError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.put("/runs/{run_id}/feedback")
async def put_feedback(run_id: str, body: fb.FeedbackIn, p: Principal = limits.FEEDBACK) -> fb.Feedback:
    """Create or replace this user's feedback on a finished run (one per run)."""
    return await asyncio.to_thread(_guard, fb.submit, p.workspace_id, run_id, body)


@router.get("/runs/{run_id}/feedback")
def get_feedback(run_id: str, p: Principal = limits.FEEDBACK) -> fb.Feedback | None:
    return fb.get_for_run(p.workspace_id, run_id)


@router.delete("/runs/{run_id}/feedback", status_code=204)
def delete_feedback(run_id: str, p: Principal = limits.FEEDBACK) -> None:
    _guard(fb.withdraw, p.workspace_id, run_id)


@router.get("/feedback")
def list_feedback(dataset_id: str | None = None, triage: str | None = None, verdict: str | None = None,
                  p: Principal = limits.FEEDBACK) -> list[fb.Feedback]:
    return fb.list_for(p.workspace_id, dataset_id, triage, verdict)


@router.get("/feedback/export")
def export_feedback(dataset_id: str | None = None, p: Principal = limits.FEEDBACK) -> list[dict]:
    return fb.export(p.workspace_id, dataset_id)


@router.patch("/feedback/{fb_id}")
async def triage_feedback(fb_id: str, body: fb.TriageIn, p: Principal = limits.FEEDBACK) -> fb.Feedback:
    return await asyncio.to_thread(_guard, fb.triage, p.workspace_id, fb_id, body)
