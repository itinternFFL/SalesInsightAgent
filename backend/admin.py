"""Admin-only profile creation, linked to real Microsoft 365 accounts.

This is now the ONLY way a profile gets created in this app - no more
self-registration or self-declared role/manager (see backend/auth.py's
callback(), which now rejects an SSO login with no existing profile
instead of auto-creating one, and backend/local_auth.py, which no longer
exposes a registration endpoint).

An admin supplies just an email. The target's real name and manager come
straight from Microsoft Graph (backend/graph_client.py - read-only, never
writes to Entra ID). If that manager doesn't have a profile yet, this
walks further up the real chain and creates every missing ancestor too,
stopping at the first ancestor who already has a profile, or the real top
of the org (no manager set) - see ACCESS-CONTROL.md.

Access itself is arbitrary depth now, not the old fixed 3-tier
manager/senior_executive/executive system - reports_to_id alone defines
the hierarchy (backend/access_control.py's get_accessible_user_ids just
walks it, with no role check).
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.access_control import employee_folder_name, require_admin
from backend.db import (
    count_admins,
    delete_profile,
    get_user_by_email,
    get_user_by_id,
    list_all_profiles,
    list_direct_reports,
    set_admin,
    update_profile,
    upsert_profile,
)
from backend.graph_client import get_graph_token, get_manager_email, get_user
from src.ingest import DATA_DIR

router = APIRouter(prefix="/admin", tags=["admin"])

# Defensive bound on how far up a manager chain to walk - not expected to
# ever bind in practice, just guards against an unexpected cycle or an
# unusually deep chain running away.
MAX_CHAIN_HOPS = 20


class CreateProfileRequest(BaseModel):
    email: str
    is_admin: bool = False  # applies ONLY to this target, never to auto-created ancestors


def resolve_chain(email: str, token: str) -> tuple[list[tuple[str, dict]], int | None]:
    """Walk from `email` up through Microsoft's real manager chain,
    collecting (email, graph_user) pairs bottom-up, until hitting an
    ancestor who already has a profile in this app or the real top of the
    org (no manager set). Returns (new_people, existing_top_parent_id) -
    new_people is empty if `email` itself already has a profile.

    Raises ValueError if `email` isn't a real account in Entra ID at all -
    an admin typo shouldn't silently create nothing and look like success.
    """
    email = email.strip().lower()
    chain: list[tuple[str, dict]] = []
    current = email
    for _ in range(MAX_CHAIN_HOPS):
        existing = get_user_by_email(current)
        if existing is not None:
            # current == email means the target itself already has a
            # profile - chain stays empty. Otherwise this is the nearest
            # already-known ancestor discovered partway up the walk.
            return chain, existing["id"]

        graph_user = get_user(current, token)
        if graph_user is None:
            if current == email:
                raise ValueError(f"{email} was not found in Entra ID.")
            # An ancestor further up vanished/is inaccessible - stop here,
            # treat this point as the effective top rather than failing
            # the whole request for the person actually being created.
            return chain, None
        chain.append((current, graph_user))

        manager_email = get_manager_email(current, token)
        if manager_email is None:
            return chain, None  # real top of the org - nobody above them
        current = manager_email
    raise ValueError(
        f"Manager chain above {email} is deeper than {MAX_CHAIN_HOPS} hops - "
        "stopping rather than risk an infinite walk."
    )


def materialize_chain(chain: list[tuple[str, dict]], top_parent_id: int | None) -> list[dict]:
    """Create/update each (email, graph_user) top-down (chain is
    bottom-up, so reversed here), linking each to the previous row's id -
    guarantees a parent always exists before a child references it."""
    created = []
    parent_id = top_parent_id
    for person_email, graph_user in reversed(chain):
        name = graph_user.get("displayName") or person_email
        row = upsert_profile(person_email, name, parent_id)
        created.append(
            {"email": row["email"], "name": row["name"], "reports_to_id": row["reports_to_id"]}
        )
        parent_id = row["id"]
    return created


@router.post("/profiles")
def create_profile(req: CreateProfileRequest, admin: dict = Depends(require_admin)):
    token = get_graph_token()
    try:
        chain, top_parent_id = resolve_chain(req.email, token)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    if not chain:
        # Already existed - still report it back so the admin gets a
        # clear "already there" result instead of an empty list.
        existing = get_user_by_email(req.email)
        result = [
            {
                "email": existing["email"],
                "name": existing["name"],
                "reports_to_id": existing["reports_to_id"],
            }
        ]
    else:
        result = materialize_chain(chain, top_parent_id)

    if req.is_admin:
        set_admin(req.email, True)

    return result


class UpdateProfileRequest(BaseModel):
    reports_to_id: int | None = None
    is_admin: bool | None = None  # omitted (None) means "leave unchanged"


def _own_file_count(row) -> int:
    folder = DATA_DIR / "employees" / employee_folder_name(row)
    return len(list(folder.glob("*.xlsx"))) if folder.is_dir() else 0


def _would_create_cycle(user_id: int, new_parent_id: int) -> bool:
    """True if walking up from new_parent_id via reports_to_id ever
    reaches user_id - i.e. the proposed reassignment would make user_id
    its own (indirect) ancestor. Bounded the same defensive way as
    resolve_chain's Graph walk."""
    current = new_parent_id
    for _ in range(1000):
        if current == user_id:
            return True
        row = get_user_by_id(current)
        if row is None or row["reports_to_id"] is None:
            return False
        current = row["reports_to_id"]
    return True  # pathologically long chain - treat as unsafe


@router.get("/profiles")
def list_profiles(admin: dict = Depends(require_admin)):
    rows = list_all_profiles()
    report_counts = {}
    for r in rows:
        report_counts[r["id"]] = 0
    for r in rows:
        if r["reports_to_id"] is not None and r["reports_to_id"] in report_counts:
            report_counts[r["reports_to_id"]] += 1

    return [
        {
            **dict(r),
            "own_file_count": _own_file_count(r),
            "direct_report_count": report_counts[r["id"]],
        }
        for r in rows
    ]


@router.patch("/profiles/{user_id}")
def update_profile_route(
    user_id: int, req: UpdateProfileRequest, admin: dict = Depends(require_admin)
):
    target = get_user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such profile.")

    reports_to_id = (
        req.reports_to_id if "reports_to_id" in req.model_fields_set else target["reports_to_id"]
    )
    if reports_to_id is not None:
        if get_user_by_id(reports_to_id) is None:
            raise HTTPException(status_code=400, detail="reports_to_id does not refer to a real profile.")
        if reports_to_id == user_id or _would_create_cycle(user_id, reports_to_id):
            raise HTTPException(status_code=400, detail="That would create a reporting-line cycle.")

    if req.is_admin is False and target["is_admin"] and count_admins() <= 1:
        raise HTTPException(status_code=400, detail="Cannot remove the last remaining admin.")

    # Name always re-synced from Graph - see module docstring's edit rules.
    token = get_graph_token()
    graph_user = get_user(target["email"], token)
    name = graph_user.get("displayName") if graph_user else target["name"]

    updated = update_profile(user_id, name, reports_to_id)
    if req.is_admin is not None:
        updated = set_admin(updated["email"], req.is_admin)

    return dict(updated)


@router.delete("/profiles/{user_id}")
def delete_profile_route(user_id: int, admin: dict = Depends(require_admin)):
    target = get_user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such profile.")
    if target["is_admin"] and count_admins() <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last remaining admin.")

    leftover_files = _own_file_count(target)
    delete_profile(user_id)
    return {"deleted": True, "leftover_files": leftover_files}
