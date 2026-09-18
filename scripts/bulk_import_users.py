"""Bulk-import employee accounts from an admin-maintained CSV, pre-populating
accounts and reporting lines in one batch from an explicit file. There is
no self-registration anywhere in this app - see ACCESS-CONTROL.md. This
is one of two ways an admin can create profiles: this script for an
explicit CSV of role tiers and reporting pairs, or backend/admin.py's
POST /admin/profiles for one person at a time with the manager chain
auto-derived from Microsoft Graph instead of typed by hand.

Role tier (manager / senior_executive / executive) AND who-reports-to-whom
both come entirely from the CSV (see employee_roles.csv.example) - nothing
here reads or writes Microsoft's real organizational directory (the
"Manager" field in Entra ID), which is shared, tenant-wide state well
beyond this app's scope. The only thing this script asks Microsoft Graph
for is each person's real display name (a read-only lookup, via the same
User.Read.All permission already granted) - purely a convenience so you
don't have to type names by hand; if a lookup fails, the row is skipped
rather than guessed.

Manual, deliberately not wired into the app itself - same pattern as
deploy/setup-folder-permissions.ps1 (see ACCESS-CONTROL.md). Safe to
re-run any time the CSV changes: existing accounts are updated in place by
email, never duplicated (backend/db.py's upsert_sso_profile).

Run with:  python scripts/bulk_import_users.py employee_roles.csv
"""

import csv
import os
import sys

import msal
import requests
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.db import ROLES, get_user_by_email, init_db, upsert_sso_profile  # noqa: E402

MS_CLIENT_ID = os.environ.get("MS_CLIENT_ID")
MS_CLIENT_SECRET = os.environ.get("MS_CLIENT_SECRET")
MS_TENANT_ID = os.environ.get("MS_TENANT_ID")

GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = ["https://graph.microsoft.com/.default"]

ROLE_ORDER = ["manager", "senior_executive", "executive"]
PARENT_ROLE = {"senior_executive": "manager", "executive": "senior_executive"}


def _get_graph_token() -> str:
    if not (MS_CLIENT_ID and MS_CLIENT_SECRET and MS_TENANT_ID):
        raise RuntimeError(
            "MS_CLIENT_ID, MS_CLIENT_SECRET, and MS_TENANT_ID must be set - see SETUP.md"
        )
    app = msal.ConfidentialClientApplication(
        MS_CLIENT_ID,
        authority=f"https://login.microsoftonline.com/{MS_TENANT_ID}",
        client_credential=MS_CLIENT_SECRET,
    )
    result = app.acquire_token_for_client(scopes=GRAPH_SCOPE)
    if "access_token" not in result:
        raise RuntimeError(
            "Could not get a Graph token - is the User.Read.All Application "
            f"permission granted admin consent? Graph error: {result.get('error_description')}"
        )
    return result["access_token"]


def _graph_get(path: str, token: str) -> dict | None:
    """Read-only Graph call - this script never writes to Microsoft's
    directory (see module docstring)."""
    resp = requests.get(
        f"{GRAPH_ROOT}{path}", headers={"Authorization": f"Bearer {token}"}
    )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def _load_csv(path: str) -> dict[str, dict]:
    """email (lowercased) -> {"role": ..., "reports_to_email": ... or None}.
    Validates shape and internal consistency only (role is a known value,
    reports_to_email - when given - refers to another row in this same
    CSV) - not Graph reachability, which is checked per-row later."""
    rows = {}
    with open(path, newline="", encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f), start=2):
            email = (row.get("email") or "").strip().lower()
            role = (row.get("role") or "").strip().lower()
            reports_to_email = (row.get("reports_to_email") or "").strip().lower() or None
            if not email:
                raise ValueError(f"{path}:{i}: missing email")
            if role not in ROLES:
                raise ValueError(f"{path}:{i}: role must be one of {sorted(ROLES)}, got {role!r}")
            if email in rows:
                raise ValueError(f"{path}:{i}: duplicate email {email}")
            if role == "manager" and reports_to_email:
                raise ValueError(f"{path}:{i}: a manager row must leave reports_to_email blank")
            if role != "manager" and not reports_to_email:
                raise ValueError(f"{path}:{i}: reports_to_email is required for a {role} row")
            rows[email] = {"role": role, "reports_to_email": reports_to_email}

    for email, row in rows.items():
        parent_email = row["reports_to_email"]
        if parent_email and parent_email not in rows:
            raise ValueError(
                f"{path}: {email}'s reports_to_email ({parent_email}) is not listed as its own row in this CSV"
            )
    return rows


def main():
    if len(sys.argv) != 2:
        print("Usage: python scripts/bulk_import_users.py <employee_roles.csv>")
        sys.exit(1)
    csv_path = sys.argv[1]

    csv_rows = _load_csv(csv_path)
    print(f"Loaded {len(csv_rows)} row(s) from {csv_path}.")

    init_db()
    token = _get_graph_token()

    email_to_id: dict[str, int] = {}
    created = updated = skipped = 0

    for role in ROLE_ORDER:
        emails = [email for email, row in csv_rows.items() if row["role"] == role]
        for email in emails:
            graph_user = _graph_get(
                f"/users/{email}?$select=id,displayName,mail,userPrincipalName", token
            )
            if graph_user is None:
                print(f"SKIPPED  {email} ({role}): not found in Entra ID")
                skipped += 1
                continue
            name = graph_user.get("displayName") or email

            reports_to_id = None
            parent_email = csv_rows[email]["reports_to_email"]
            if parent_email:
                parent_role = csv_rows[parent_email]["role"]
                if parent_role != PARENT_ROLE[role]:
                    print(
                        f"SKIPPED  {email} ({role}): reports_to_email {parent_email} "
                        f"is a {parent_role}, expected a {PARENT_ROLE[role]}"
                    )
                    skipped += 1
                    continue
                reports_to_id = email_to_id.get(parent_email)
                if reports_to_id is None:
                    # Shouldn't happen given ROLE_ORDER processing, but don't
                    # silently guess if it somehow does (e.g. the parent row
                    # was itself skipped for being missing from Entra ID).
                    print(f"SKIPPED  {email} ({role}): {parent_email} was not imported")
                    skipped += 1
                    continue

            # role/parent-role shape (manager -> senior_executive ->
            # executive) is already fully validated above (the
            # PARENT_ROLE check, plus _load_csv's manager-row-has-no-
            # parent check) - no separate validation call needed here.
            existed = get_user_by_email(email) is not None
            user_row = upsert_sso_profile(email, name, role, reports_to_id)
            email_to_id[email] = user_row["id"]
            if existed:
                print(f"UPDATED  {email} ({role})")
                updated += 1
            else:
                print(f"CREATED  {email} ({role})")
                created += 1

    print()
    print(f"Done. {created} created, {updated} updated, {skipped} skipped.")


if __name__ == "__main__":
    main()
