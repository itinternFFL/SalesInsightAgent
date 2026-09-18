"""One-time bootstrap: create (or promote) the very first Admin.

Chicken-and-egg problem: profiles can now only be created by an Admin
(backend/admin.py), but the very first Admin can't be created that way
since none exists yet. This script does the same thing an in-app profile
creation would do - resolve the target's real name/manager chain from
Microsoft Graph and auto-create any missing ancestors - then grants them
admin rights directly. Manual, run once directly on the server by whoever
has file/deploy access - same deliberately-manual pattern as
scripts/bulk_import_users.py and deploy/setup-folder-permissions.ps1.

Run with:  python scripts/make_admin.py you@faujifoods.com
"""

import os
import sys

from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.admin import materialize_chain, resolve_chain  # noqa: E402
from backend.db import init_db, set_admin  # noqa: E402
from backend.graph_client import get_graph_token  # noqa: E402


def main():
    if len(sys.argv) != 2:
        print("Usage: python scripts/make_admin.py <email>")
        sys.exit(1)
    email = sys.argv[1].strip().lower()

    init_db()
    token = get_graph_token()

    try:
        chain, top_parent_id = resolve_chain(email, token)
    except ValueError as e:
        print(f"FAILED: {e}")
        sys.exit(1)

    if chain:
        created = materialize_chain(chain, top_parent_id)
        print(f"Created/updated {len(created)} profile(s) resolving {email}'s chain:")
        for row in created:
            print(f"  {row['email']} ({row['name']})")
    else:
        print(f"{email} already has a profile.")

    set_admin(email, True)
    print(f"\n{email} is now an admin.")


if __name__ == "__main__":
    main()
