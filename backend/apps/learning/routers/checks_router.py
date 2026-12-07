from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from apps.agents.routers.agent_router import Db, OwnedAgent
from apps.credentials.models.credential import Deleted
from apps.learning.models.checks import Check, CheckDetail, CheckEdit, Checks, NewCheck
from apps.learning.models.learning import RejectBody
from apps.learning.repositories import checks as repo
from apps.learning.services import checks
from core.auth import current_user
from core.config import get_settings

router = APIRouter(prefix="/api/agents/{agent_id}/checks", dependencies=[Depends(current_user)], tags=["checks"])
LIST_MAX = 200


@router.get("", summary="The workspace's checks and drafted checks, newest first")
async def list_checks(agent_id: OwnedAgent, session: Db, status: Annotated[Literal["draft", "saved", "rejected"] | None, Query()] = None) -> Checks:
    return Checks(checks=await repo.list_for(session, agent_id, status, LIST_MAX))


@router.get("/{check_id}", summary="One check, with whether its starting state is still in the workspace")
async def get_check(agent_id: OwnedAgent, check_id: str, session: Db) -> CheckDetail:
    found = await repo.get(session, agent_id, check_id)
    if found is None:
        raise checks.not_found()
    ok = await checks.snapshot_ok(get_settings(), agent_id, found["tree"])
    return CheckDetail(**found, snapshot="ok" if ok else "missing")


@router.post("", status_code=201, summary="Make a check from a turn of one of this workspace's chats")
async def create_check(agent_id: OwnedAgent, body: NewCheck, session: Db) -> Check:
    return Check(**await checks.create(get_settings(), session, agent_id, body, datetime.now(UTC)))


@router.post("/{check_id}/save", summary="Keep a drafted check, as it is or edited")
async def save_check(agent_id: OwnedAgent, check_id: str, body: CheckEdit, session: Db) -> Check:
    return Check(**await checks.save(session, agent_id, check_id, body, datetime.now(UTC)))


@router.post("/{check_id}/reject", summary="Turn a drafted check down, saying why for later reviews")
async def reject_check(agent_id: OwnedAgent, check_id: str, body: RejectBody, session: Db) -> Check:
    return Check(**await checks.reject(get_settings(), session, agent_id, check_id, body.reason.strip() or body.reason, datetime.now(UTC)))


@router.patch("/{check_id}", summary="Change a saved check's title, expected result, setup or graders")
async def edit_check(agent_id: OwnedAgent, check_id: str, body: CheckEdit, session: Db) -> Check:
    return Check(**await checks.edit(session, agent_id, check_id, body, datetime.now(UTC)))


@router.delete("/{check_id}", summary="Delete a check and stop keeping its starting state")
async def delete_check(agent_id: OwnedAgent, check_id: str, session: Db) -> Deleted:
    await checks.delete(get_settings(), session, agent_id, check_id)
    return Deleted(deleted=True)
