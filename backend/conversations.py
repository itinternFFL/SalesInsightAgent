"""Per-user chat history as multiple named conversations - a sidebar of
past chats, switchable, like ChatGPT. Ownership is checked against the
real session user on every route, not just hidden in the UI - a user can
never read/rename/delete another user's conversation by guessing its id.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.auth import get_current_user
from backend.db import (
    create_conversation,
    delete_conversation,
    get_conversation,
    get_messages,
    list_conversations,
    rename_conversation,
)

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


class CreateConversationRequest(BaseModel):
    title: str = "New chat"


class RenameConversationRequest(BaseModel):
    title: str


def _owned_conversation(conversation_id: int, user: dict):
    row = get_conversation(conversation_id)
    if row is None or row["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="No such conversation.")
    return row


@router.get("")
def list_my_conversations(user: dict = Depends(get_current_user)):
    return [dict(r) for r in list_conversations(user["id"])]


@router.post("")
def create_my_conversation(req: CreateConversationRequest, user: dict = Depends(get_current_user)):
    return dict(create_conversation(user["id"], req.title))


@router.get("/{conversation_id}/messages")
def get_conversation_messages(conversation_id: int, user: dict = Depends(get_current_user)):
    _owned_conversation(conversation_id, user)
    return [dict(r) for r in get_messages(conversation_id)]


@router.patch("/{conversation_id}")
def rename_my_conversation(
    conversation_id: int, req: RenameConversationRequest, user: dict = Depends(get_current_user)
):
    _owned_conversation(conversation_id, user)
    return dict(rename_conversation(conversation_id, req.title))


@router.delete("/{conversation_id}")
def delete_my_conversation(conversation_id: int, user: dict = Depends(get_current_user)):
    _owned_conversation(conversation_id, user)
    delete_conversation(conversation_id)
    return {"deleted": True}
