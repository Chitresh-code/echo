from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from apps.agents.routers.agent_router import CurrentUser, Db, OwnedAgent
from apps.credentials.models.credential import Deleted
from apps.learning.models.check_runs import CheckRun, CheckRunDetail, CheckRuns, NewCheckRun
from apps.learning.repositories import check_runs as repo
from apps.learning.services import check_runs
from core.auth import current_user
from core.config import get_settings

router = APIRouter(prefix="/api/agents/{agent_id}/check-runs", dependencies=[Depends(current_user)], tags=["check runs"])


@router.get("", summary="The workspace's check runs, newest first")
async def list_runs(agent_id: OwnedAgent, session: Db) -> CheckRuns:
    return CheckRuns(runs=await repo.list_for(session, agent_id, check_runs.KEEP))


@router.post("", status_code=201, summary="Run the workspace's saved checks with and without what it learned")
async def start_run(agent_id: OwnedAgent, user: CurrentUser, body: NewCheckRun, session: Db) -> CheckRun:
    return CheckRun(**await check_runs.create(get_settings(), session, agent_id, user.id, body, datetime.now(UTC)))


@router.get("/{run_id}", summary="A check run's report per check and arm, with every trial")
async def get_run(agent_id: OwnedAgent, run_id: str, session: Db) -> CheckRunDetail:
    run = await check_runs.get(session, agent_id, run_id)
    return CheckRunDetail(**check_runs.report(run, await repo.trials_of(session, run_id)))


@router.post("/{run_id}/stop", summary="Stop a check run; running trials are cut off and the rest skipped")
async def stop_run(agent_id: OwnedAgent, run_id: str, session: Db) -> CheckRun:
    return CheckRun(**await check_runs.stop(session, agent_id, run_id, datetime.now(UTC)))


@router.delete("/{run_id}", summary="Delete a finished check run and its trials")
async def delete_run(agent_id: OwnedAgent, run_id: str, session: Db) -> Deleted:
    await check_runs.delete(session, agent_id, run_id)
    return Deleted(deleted=True)
