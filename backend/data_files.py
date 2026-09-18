"""Per-user data-folder access: viewing (everyone, for their own scope) and
managing (own folder only) the sales report files behind RBAC.

Own folder: full management (list, upload/replace via the existing
POST /api/upload and POST /api/upload/resolve in backend/main.py - reused
as-is, not duplicated here - plus DELETE below). A reportee's folder:
view-only, no matter how the current user is positioned in the hierarchy
- see ACCESS-CONTROL.md.

Reuses backend/access_control.py's existing building blocks
(get_accessible_user_ids, employee_folder_name, find_owning_employee_folder)
rather than re-deriving scope logic here.
"""

from fastapi import APIRouter, Depends, HTTPException

from backend.access_control import (
    employee_folder_name,
    find_owning_employee_folder,
    get_accessible_user_ids,
)
from backend.auth import get_current_user
from backend.db import get_user_by_id
from src.ingest import DATA_DIR, parse_upload

router = APIRouter(prefix="/api/data", tags=["data"])

LEGACY_SENTINEL_ID = "legacy"


def describe_file(path) -> dict:
    """The same parser POST /api/upload uses (src.ingest.parse_upload),
    fed an already-saved file's bytes instead of a fresh upload's - so an
    existing file gets the identical month/row-count/net-sale-total
    breakdown a new upload's confirmation summary would show."""
    result = parse_upload(path.read_bytes(), path.name)
    return {
        "filename": path.name,
        "month": result.month,
        "size_bytes": path.stat().st_size,
        "sheets": [
            {
                "name": s.sheet_name,
                "rows": s.row_count,
                "net_sale_total": float(s.df["net_sale"].sum()) if len(s.df) else 0.0,
            }
            for s in result.sheets
        ],
    }


@router.get("/scope")
def get_scope(user: dict = Depends(get_current_user)):
    accessible_ids = get_accessible_user_ids(user)
    entries = []
    for uid in sorted(accessible_ids):
        row = get_user_by_id(uid)
        if row is None:
            continue
        entries.append(
            {
                "id": row["id"],
                "name": row["name"],
                "email": row["email"],
                "can_edit": row["id"] == user["id"],
            }
        )
    if user["reports_to_id"] is None and any(DATA_DIR.glob("*.xlsx")):
        entries.append(
            {"id": LEGACY_SENTINEL_ID, "name": "Unattributed (legacy)", "email": None, "can_edit": False}
        )
    return entries


@router.get("/{target_id}/files")
def list_files(target_id: str, user: dict = Depends(get_current_user)):
    accessible_ids = get_accessible_user_ids(user)
    is_legacy = target_id == LEGACY_SENTINEL_ID
    if is_legacy:
        if user["reports_to_id"] is not None:
            raise HTTPException(status_code=403, detail="You don't have permission to view this folder.")
        folder = DATA_DIR
        can_edit = False
    else:
        uid = int(target_id)
        if uid not in accessible_ids:
            raise HTTPException(status_code=403, detail="You don't have permission to view this folder.")
        row = get_user_by_id(uid)
        if row is None:
            raise HTTPException(status_code=404, detail="No such profile.")
        folder = DATA_DIR / "employees" / employee_folder_name(row)
        can_edit = uid == user["id"]

    if not folder.is_dir():
        return {"can_edit": can_edit, "files": []}
    files = sorted(folder.glob("*.xlsx"))
    return {"can_edit": can_edit, "files": [describe_file(p) for p in files]}


@router.delete("/files/{filename}")
def delete_file(filename: str, user: dict = Depends(get_current_user)):
    owning_folder = find_owning_employee_folder(filename, DATA_DIR)
    if owning_folder != employee_folder_name(user):
        raise HTTPException(status_code=403, detail="You can only delete files in your own folder.")

    path = DATA_DIR / "employees" / owning_folder / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    path.unlink()

    from backend.main import _refresh_state  # local import - avoids a circular top-level import

    _refresh_state()
    return {"deleted": True}
