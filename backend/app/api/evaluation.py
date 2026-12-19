"""The evaluation results page (IIAPP-10): saved runs and the comparison with the v1 baseline.

Read only, for leads and admins (`eval:run`): the runs are written on the
command line (`python -m app.ai.evaluation.full`), never through the API.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.security import requires
from app.core.config import get_settings
from app.core.permissions import Permission
from app.schemas.evaluation import Comparison, RunDetail, RunSummary
from app.services.evaluation_service import EvaluationService

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


def get_evaluation_service() -> EvaluationService:
    return EvaluationService(get_settings())


Service = Annotated[EvaluationService, Depends(get_evaluation_service)]
# Checked again by the service (a timestamp like 20261219-124523), so only files
# in evaluation/results/ can ever be read.
RunId = Annotated[str, Path(max_length=32, description="Run id, e.g. 20261219-124523")]
NOT_FOUND: dict[int | str, dict[str, str]] = {404: {"description": "Not found"}}


@router.get("/comparison")
@requires(Permission.EVAL_RUN)
def comparison(service: Service) -> Comparison:
    """The v1 baseline next to the newest single-agent and multi-agent runs."""
    return service.comparison()


@router.get("/runs")
@requires(Permission.EVAL_RUN)
def list_runs(service: Service) -> list[RunSummary]:
    """Every saved run, newest first."""
    return service.list_runs()


@router.get("/runs/{run_id}", responses=NOT_FOUND)
@requires(Permission.EVAL_RUN)
def get_run(run_id: RunId, service: Service) -> RunDetail:
    """One run: its metrics next to the v1 baseline, per scenario and per question."""
    return service.get_run(run_id)
