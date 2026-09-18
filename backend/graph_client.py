"""Minimal, read-only Microsoft Graph client - shared by backend/admin.py
and scripts/{bulk_import_users,make_admin}.py. Every call here is a GET;
nothing in this app ever writes to Entra ID's directory (see
ACCESS-CONTROL.md and backend/admin.py's module docstring for why that
matters).

Uses the same MS_CLIENT_ID / MS_CLIENT_SECRET / MS_TENANT_ID already used
for interactive sign-in (backend/auth.py), via MSAL's client-credentials
flow instead of the delegated auth-code flow - this needs the separate
User.Read.All Application permission (admin-consented once, see
SETUP.md), since it reads the whole directory rather than just the
signed-in user's own profile.
"""

import os

import msal
import requests

MS_CLIENT_ID = os.environ.get("MS_CLIENT_ID")
MS_CLIENT_SECRET = os.environ.get("MS_CLIENT_SECRET")
MS_TENANT_ID = os.environ.get("MS_TENANT_ID")

GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = ["https://graph.microsoft.com/.default"]


def get_graph_token() -> str:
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


def graph_get(path: str, token: str) -> dict | None:
    """Read-only - see module docstring. Returns None on a 404 (e.g. no
    manager set, or the email doesn't exist in the tenant)."""
    resp = requests.get(f"{GRAPH_ROOT}{path}", headers={"Authorization": f"Bearer {token}"})
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def person_email(graph_user: dict) -> str:
    return (graph_user.get("mail") or graph_user.get("userPrincipalName") or "").lower()


def get_user(email: str, token: str) -> dict | None:
    return graph_get(f"/users/{email}?$select=id,displayName,mail,userPrincipalName", token)


def get_manager_email(email: str, token: str) -> str | None:
    manager = graph_get(f"/users/{email}/manager?$select=mail,userPrincipalName", token)
    if manager is None:
        return None
    email = person_email(manager)
    return email or None
