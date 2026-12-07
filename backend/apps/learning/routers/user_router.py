from fastapi import APIRouter

from apps.agents.models.knowledge import Note, Skills
from apps.agents.routers.agent_router import CurrentUser
from apps.agents.services import knowledge_service
from apps.credentials.models.credential import Deleted
from core.config import get_settings

# The signed-in user's own notes and skills, which load in every workspace they own. Only ever the
# caller's: the user id comes from the session, never from the path.
router = APIRouter(prefix="/api/user", tags=["knowledge"])


@router.get("/notes", summary="Your own notes, which load in every workspace, newest first")
async def list_user_notes(user: CurrentUser) -> list[Note]:
    return knowledge_service.list_notes(get_settings(), user.id, "user")


@router.delete("/notes/{name}", summary="Forget one of your own notes")
async def delete_user_note(user: CurrentUser, name: str) -> Deleted:
    knowledge_service.delete_note(get_settings(), user.id, name, "user")
    return Deleted(deleted=True)


@router.get("/skills", summary="Your own skills, which load in every workspace")
async def list_user_skills(user: CurrentUser) -> Skills:
    return await knowledge_service.list_user_skills(get_settings(), user.id)


@router.delete("/skills/{name}", summary="Remove one of your own skills")
async def delete_user_skill(user: CurrentUser, name: str) -> Deleted:
    await knowledge_service.delete_user_skill(get_settings(), user.id, name)
    return Deleted(deleted=True)
