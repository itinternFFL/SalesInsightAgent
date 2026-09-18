"""Email/password sign-IN - an alternative to Microsoft SSO (backend/auth.py)
for an account that already exists, not a way to create one. There is no
self-registration here (or anywhere else in the app) - every profile is
created by an admin, linked to a real Microsoft 365 account
(backend/admin.py, scripts/make_admin.py) - see ACCESS-CONTROL.md.

Sessions set here use the same shape as backend/auth.py's Microsoft flow
(request.session["user"] = {"id": ...}), so get_current_user and every
protected route work identically regardless of which path a user signed
in through.
"""

import bcrypt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.db import get_user_by_email

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


def _public_user(user_row) -> dict:
    return {
        "id": user_row["id"],
        "name": user_row["name"],
        "email": user_row["email"],
        "reports_to_id": user_row["reports_to_id"],
        "is_admin": bool(user_row["is_admin"]),
    }


def _set_session(request: Request, user_row) -> dict:
    request.session["user"] = {"id": user_row["id"]}
    return _public_user(user_row)


@router.post("/login-password")
def login_password(req: LoginRequest, request: Request):
    email = req.email.strip().lower()
    user_row = get_user_by_email(email)

    # Same generic error either way - don't reveal whether the email exists.
    invalid = HTTPException(status_code=401, detail="Invalid email or password.")
    if user_row is None or user_row["password_hash"] is None:
        raise invalid
    if not bcrypt.checkpw(req.password.encode("utf-8"), user_row["password_hash"].encode("utf-8")):
        raise invalid

    return _set_session(request, user_row)
