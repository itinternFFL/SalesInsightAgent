"""Role-based access control: who can see whose uploaded sales data.

Hierarchy is arbitrary depth, mirroring each person's real Microsoft 365
manager chain exactly (no fixed number of tiers) - a user's visibility is
scoped to their own reporting branch, walked downward from themselves via
reports_to_id, however many levels that branch actually has. Profiles
(and reports_to_id) are only ever created by an admin via backend/admin.py
- see ACCESS-CONTROL.md for the full model, the "unattributed legacy
data" policy, and the deleted/unassigned-manager edge case.

File OWNERSHIP is determined by the filesystem, not the database: each
employee's uploads live in data/employees/<name>/ (see
ACCESS-CONTROL.md's "On-disk layout"), and that folder location is what
get_accessible_filenames() and find_owning_employee_folder() read - not
backend/db.py's file_uploads table, which exists only as an upload-time
audit log now (who/when), not an access-control source of truth. Only the
REPORTING HIERARCHY (who reports to whom) still comes from the database,
since that relationship has no filesystem representation.

Nothing here is cached across requests: every call re-reads the users
table and re-lists the relevant folders, so a hierarchy change
(reassigning someone to a different manager) or a new upload is reflected
on the very next request, for every affected user, with no invalidation
step needed. The only cache backend/main.py keeps is on the expensive
part (embedding a filtered chunk index), keyed by the resulting
accessible-filenames set.

Queries are answered ONLY from the asker's own scoped data - there is
deliberately no separate check anywhere that compares a question against
data outside that scope, even just to decide whether to refuse faster.
An earlier version did (find_out_of_scope_entity, since removed): it
matched question text against known values from the WHOLE dataset to
short-circuit an out-of-scope question before running retrieval. Removed
because that still means comparing against data outside the asker's
authorization, in principle, even though no row content was ever exposed
- see ACCESS-CONTROL.md's "Queries never reference data outside the
asker's scope" for the reasoning and what was given up (a ~400ms fast
refusal) to keep that property absolute.
"""

import re
from pathlib import Path

from fastapi import Depends, HTTPException

from backend.auth import get_current_user
from backend.db import get_user_by_id, list_direct_reports


def get_accessible_user_ids(user_row) -> set[int]:
    """Self, plus every user reachable by walking down the reports_to_id
    chain (not just direct reports) - i.e. the user's own branch only.
    Arbitrary depth, not tied to any fixed role tier - someone with no
    reports simply gets back {self} once the walk below finds nothing to
    add, so this needs no role check at all."""
    uid = user_row["id"]

    accessible = {uid}
    frontier = [uid]
    while frontier:
        children = list_direct_reports(frontier)
        new_children = [c for c in children if c not in accessible]
        if not new_children:
            break
        accessible.update(new_children)
        frontier = new_children
    return accessible


def employee_folder_name(user_row) -> str:
    """Filesystem-safe subfolder name for this user's own uploads, under
    data/employees/<name>/ - falls back to a user-id-based name if the
    display name sanitizes to nothing (e.g. all-invalid characters). The
    single definition of "this user's folder," used both when writing a
    new upload (backend/main.py) and when reading who owns what (below) -
    keeping upload and read paths in agreement is what makes the folder a
    reliable source of truth instead of two things that could drift."""
    safe = re.sub(r'[<>:"/\\|?*]', "", user_row["name"]).strip()
    return safe or f"user{user_row['id']}"


def get_accessible_filenames(user_row, data_dir: Path) -> set[str]:
    """Which source_file values (see src/ingest.py's COMMON_COLUMNS) this
    user's sales-data queries should be scoped to - read directly from the
    filesystem, not a database table (see module docstring).

    data_dir: the data/ directory (backend/main.py's DATA_DIR). Legacy
    files sit directly in it; employee-owned files sit under
    data_dir/employees/<name>/.
    """
    accessible_user_ids = get_accessible_user_ids(user_row)
    accessible: set[str] = set()

    # Every format the unified ingestion pipeline (src/generic_index.py)
    # can read - sales/finance/any spreadsheet, PDF, Word, or plain text.
    # Previously only .xlsx was globbed here, which silently excluded any
    # uploaded PDF/Word/text file from every user's RBAC scope (and thus
    # from chat) even though it was correctly parsed - fixed alongside
    # adding general document support, since it's the same class of bug.
    extensions = ("xlsx", "pdf", "docx", "txt")

    # Legacy/unattributed data (predates per-employee folders): visible
    # only to whoever is at the top of their own branch (no manager above
    # them - the role-agnostic equivalent of the old "manager" tier, the
    # broadest legitimate visibility) rather than everyone or no one - see
    # ACCESS-CONTROL.md's "Unattributed data" section.
    if user_row["reports_to_id"] is None:
        for ext in extensions:
            for path in data_dir.glob(f"*.{ext}"):
                accessible.add(path.name)

    # Employee-owned files: whatever's actually sitting in each accessible
    # person's own folder, read fresh every call - no separate ownership
    # record to fall out of sync with reality.
    employees_root = data_dir / "employees"
    for uid in accessible_user_ids:
        member_row = get_user_by_id(uid)
        if member_row is None:
            continue  # deleted since the hierarchy walk read them
        member_folder = employees_root / employee_folder_name(member_row)
        if member_folder.is_dir():
            for ext in extensions:
                for path in member_folder.glob(f"*.{ext}"):
                    accessible.add(path.name)

    return accessible


def get_accessible_doc_paths(user_row, docs_dir: Path) -> set[Path]:
    """The general-document counterpart to get_accessible_filenames() -
    see backend/documents.py and this phase's plan file. Returns full
    paths, not just filenames: unlike sales rows (which all live in one
    master_df filtered by source_file), each document is read and chunked
    independently, so backend/main.py's chat wiring needs the actual
    paths to read bytes from, not a name to filter a shared table by.
    No legacy/unattributed concept here - documents/ is a brand-new tree
    with nothing pre-existing at its top level."""
    accessible_user_ids = get_accessible_user_ids(user_row)
    accessible: set[Path] = set()
    employees_root = docs_dir / "employees"
    extensions = ("pdf", "docx", "xlsx", "txt")

    for uid in accessible_user_ids:
        member_row = get_user_by_id(uid)
        if member_row is None:
            continue
        member_folder = employees_root / employee_folder_name(member_row)
        if member_folder.is_dir():
            for ext in extensions:
                accessible.update(member_folder.glob(f"*.{ext}"))

    return accessible


def find_owning_employee_folder(filename: str, data_dir: Path) -> str | None:
    """Which employee subfolder (if any) currently contains a file with
    this exact name - the folder location IS the ownership record, so
    this is the single check both get_accessible_filenames (read access)
    and backend/main.py's replace-permission check are built on. None
    means the file is a legacy/unattributed top-level file, not owned by
    any specific employee."""
    employees_root = data_dir / "employees"
    if not employees_root.is_dir():
        return None
    matches = list(employees_root.rglob(filename))
    return matches[0].parent.name if matches else None


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    """FastAPI dependency for backend/admin.py's endpoints - 403s unless
    the current user has been granted admin rights (backend/db.py's
    set_admin). This is the only way profiles get created now - see
    ACCESS-CONTROL.md."""
    if not user["is_admin"]:
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user
