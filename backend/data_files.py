"""Per-user data-folder access: viewing (everyone, for their own scope)
and managing (own folder only) EVERY file type uniformly - sales reports,
finance sheets, HR policies, contracts, anything - one file API, no
separate "Data" vs "Documents" split. See backend/main.py's /api/upload
(for adding/replacing a file - unchanged, reused as-is) and
ACCESS-CONTROL.md for the hierarchy rule this enforces.

Reuses backend/access_control.py's existing building blocks
(get_accessible_user_ids, employee_folder_name, find_owning_employee_folder)
rather than re-deriving scope logic here, and src/generic_index.py's
read_tables() so this page's file preview and the actual chat index agree
on what a file "is" (tabular vs. prose).
"""

from fastapi import APIRouter, Depends, HTTPException

from backend.access_control import (
    employee_folder_name,
    find_owning_employee_folder,
    get_accessible_filenames,
    get_accessible_user_ids,
)
from backend.auth import get_current_user
from backend.db import (
    delete_file_metadata,
    get_all_file_metadata,
    get_file_metadata,
    get_user_by_id,
)
from src.column_roles import infer_roles
from src.doc_ingest import extract_chunks as extract_prose_chunks
from src.file_types import detect_file_type
from src.generic_index import read_tables
from src.ingest import DATA_DIR

router = APIRouter(prefix="/api/data", tags=["data"])

LEGACY_SENTINEL_ID = "legacy"
FILE_EXTENSIONS = ("xlsx", "pdf", "docx", "txt")


def describe_file(path) -> dict:
    """Tabular (any spreadsheet-shaped file, or a table found in a PDF/
    Word doc): the auto-detected metric totals, same numbers chat answers
    from. Prose (no table found): a short text preview instead - there's
    no fixed schema to summarize. One function, branching on what's
    actually there, not on file extension."""
    file_bytes = path.read_bytes()
    file_type = detect_file_type(file_bytes)

    tables = []
    try:
        tables = read_tables(path, file_type)
    except Exception:
        tables = []

    result = {"filename": path.name, "size_bytes": path.stat().st_size}

    meta = get_file_metadata(path.name)
    if meta is not None:
        result["metadata"] = {
            "description": meta["description"],
            "period": meta["period"],
            "category": meta["category"],
        }

    if tables:
        sheets = []
        for df, label in tables:
            roles = infer_roles(df)
            sheets.append({
                "name": label,
                "rows": len(df),
                "metrics": {
                    m: float(df[m].sum()) for m in roles["metrics"]
                },
            })
        result["sheets"] = sheets
    else:
        try:
            chunks = extract_prose_chunks(file_bytes, path.name)
            result["preview"] = chunks[0]["text"][:300] if chunks else ""
        except Exception:
            result["preview"] = ""

    return result


@router.get("/categories")
def list_categories(user: dict = Depends(get_current_user)):
    """Every distinct category already typed in on a file `user` can see -
    powers the upload-details popup's category dropdown (see
    frontend/src/UploadDetailsModal.jsx), so a category someone typed once
    shows up as a suggestion next time instead of being retyped from
    scratch. Scoped the same way every other read here is - never
    surfaces a category used only on a file outside the asker's own
    accessible branch."""
    accessible = get_accessible_filenames(user, DATA_DIR)
    metadata = get_all_file_metadata()
    categories = {
        metadata[name]["category"]
        for name in accessible
        if name in metadata and metadata[name]["category"]
    }
    return sorted(categories)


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
    has_legacy_files = any(
        path for ext in FILE_EXTENSIONS for path in DATA_DIR.glob(f"*.{ext}")
    )
    if user["reports_to_id"] is None and has_legacy_files:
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
    files = sorted(
        path for ext in FILE_EXTENSIONS for path in folder.glob(f"*.{ext}")
    )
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
    delete_file_metadata(filename)

    from backend.main import _refresh_state  # local import - avoids a circular top-level import

    _refresh_state()
    return {"deleted": True}
