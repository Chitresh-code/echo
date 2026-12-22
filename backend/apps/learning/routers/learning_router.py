from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from apps.agents.routers.agent_router import CurrentUser, Db, OwnedAgent
from apps.chat.repositories import chats
from apps.chat.services import turn_service
from apps.credentials.models.credential import Deleted
from apps.learning.models.learning import AcceptBody, Budget, MoveBody, Ledger, LedgerEntry, Policy, Proposal, ProposalDetail, Proposals, RejectBody, Review, Reviews
from apps.learning.repositories import learning
from apps.learning.services import proposals, scheduler
from core.auth import current_user
from core.config import get_settings
from core.errors import AppError

router = APIRouter(prefix="/api/agents/{agent_id}", dependencies=[Depends(current_user)], tags=["learning"])
LIST_MAX = 200


def _proposal_not_found() -> AppError:
    return AppError(404, "proposal_not_found", "This workspace has no proposal with this id.")


@router.get("/proposals", summary="What the reviewer proposes the workspace keeps, newest first")
async def list_proposals(agent_id: OwnedAgent, session: Db, status: Annotated[Literal["open", "gating", "held", "accepted", "rejected"] | None, Query()] = "open") -> Proposals:
    return Proposals(proposals=await learning.proposals_for(session, agent_id, status, LIST_MAX))


@router.get("/proposals/{proposal_id}", summary="One proposal, with what its target holds now")
async def get_proposal(agent_id: OwnedAgent, proposal_id: str, session: Db, user: CurrentUser) -> ProposalDetail:
    found = await learning.proposal(session, agent_id, proposal_id)
    if found is None:
        raise _proposal_not_found()
    now = await proposals.read_learned(get_settings(), agent_id, user.id)
    text = now.get(found["kind"], found["target"], found["scope"])
    current = None if text is None else {"files": {"SKILL.md": text}} if found["kind"] == "skill" else {"text": text}
    return ProposalDetail(**found, current=current, stale=found["status"] in ("open", "held") and proposals.stale(found, now))


# The user id passed on is always the signed-in user, who owns the workspace (OwnedAgent checked it),
# so user scope items are only ever the workspace owner's own.
@router.post(
    "/proposals/{proposal_id}/accept",
    summary="Keep a proposal, as it is or with edited content, scope or load",
    description="200 with the ledger entry when the change was applied; 202 with the proposal, now gating, when its gate run started.",
)
async def accept_proposal(agent_id: OwnedAgent, proposal_id: str, body: AcceptBody, session: Db, user: CurrentUser, response: Response) -> LedgerEntry | Proposal:
    row = await proposals.accept(
        get_settings(), session, agent_id, user.id, proposal_id, body.content, "user", datetime.now(UTC), body.scope, body.load, body.override_reason,
    )
    if row is not None:
        return LedgerEntry(**row)
    response.status_code = 202
    return Proposal(**await learning.proposal(session, agent_id, proposal_id))


@router.post("/learning/move", summary="Move a note or skill between this workspace and your own scope, or change how a note loads")
async def move_learned(agent_id: OwnedAgent, body: MoveBody, session: Db, user: CurrentUser) -> LedgerEntry:
    return LedgerEntry(**await proposals.move(get_settings(), session, agent_id, user.id, body, datetime.now(UTC)))


@router.get("/learning/budget", summary="How full each budget of this workspace and of your own scope is")
async def get_budget(agent_id: OwnedAgent, user: CurrentUser) -> Budget:
    now = await proposals.read_learned(get_settings(), agent_id, user.id)
    return Budget(**proposals.budget(now))


@router.post("/proposals/{proposal_id}/reject", summary="Turn a proposal down, saying why for later reviews")
async def reject_proposal(agent_id: OwnedAgent, proposal_id: str, body: RejectBody, session: Db) -> Proposal:
    await proposals.reject(session, agent_id, proposal_id, body.reason.strip() or body.reason, datetime.now(UTC))
    return Proposal(**await learning.proposal(session, agent_id, proposal_id))


@router.get("/reviews", summary="The workspace's reviews, newest first")
async def list_reviews(agent_id: OwnedAgent, session: Db, chat_id: str | None = None) -> Reviews:
    return Reviews(reviews=await learning.reviews_for(session, agent_id, chat_id, LIST_MAX))


@router.post("/chats/{chat_id}/review", status_code=202, summary="Review a chat now instead of when it goes quiet")
async def review_chat(agent_id: OwnedAgent, chat_id: str, session: Db) -> Review:
    # A turn is stored just after its stream ends; reviewing before that would leave the newest message out.
    if not await turn_service.stored(agent_id, chat_id):
        raise AppError(409, "chat_busy", "This chat's last reply is still running or being saved. Ask for the review again once it has finished.")
    if await chats.get(session, agent_id, chat_id) is None:
        raise AppError(404, "chat_not_found", "This workspace has no chat with this id.")
    review = await learning.review_now(session, agent_id, chat_id, datetime.now(UTC))
    if review is None:
        raise AppError(409, "nothing_to_review", "Every finished turn of this chat was already reviewed.")
    await session.commit()
    scheduler.wake()
    return Review(**review)


@router.get("/ledger", summary="Every change the workspace kept from a proposal, newest first")
async def list_ledger(agent_id: OwnedAgent, session: Db, outcome: Annotated[Literal["watching", "missed", "held"] | None, Query()] = None) -> Ledger:
    return Ledger(entries=await learning.ledger_for(session, agent_id, LIST_MAX, outcome))


@router.get("/write-policy", summary="The reasons proposals were rejected, which every review reads")
async def list_policy(agent_id: OwnedAgent, session: Db) -> Policy:
    return Policy(entries=await learning.policy_for(session, agent_id, LIST_MAX))


@router.delete("/write-policy/{entry_id}", summary="Stop reviews from reading one rejection reason")
async def delete_policy(agent_id: OwnedAgent, entry_id: str, session: Db) -> Deleted:
    if not await learning.delete_policy(session, agent_id, entry_id):
        raise AppError(404, "policy_not_found", "This workspace has no rejection reason with this id.")
    await session.commit()
    return Deleted(deleted=True)
