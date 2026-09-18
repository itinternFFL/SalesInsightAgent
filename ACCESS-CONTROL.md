# Role-Based Access Control

Who can see which sales data, based on an arbitrary-depth reporting
hierarchy that mirrors each person's real Microsoft 365 manager chain.

## The hierarchy

Every user has a `reports_to_id` pointing at the user one level up
(`NULL` for someone at the top of their own branch). This lives in the
`users` table in `db/users.db` (see `backend/db.py`). There is no fixed
number of tiers or role labels (an earlier version had a fixed
manager/senior_executive/executive 3-tier shape - retired; the `role`
column still exists in the schema but is no longer read by anything
access-related, kept only to avoid a destructive migration) - a branch is
exactly as deep as the real org chart it was built from.

**Profiles are admin-created, not self-declared, and always linked to a
real Microsoft 365 account.** There is no self-registration anywhere in
the app. An admin (a user with `is_admin` set - `backend/db.py`'s
`set_admin`) creates a profile by supplying just an email
(`POST /admin/profiles`, `backend/admin.py`); the person's real name and
manager are pulled from Microsoft Graph (read-only - see
`backend/graph_client.py`), and if that manager doesn't have a profile
yet, every missing ancestor above them is created automatically too,
walking the real chain until it hits someone who already has a profile
or the real top of the organization. A Microsoft SSO login for an email
with no existing profile is rejected (`backend/auth.py`'s `callback()`,
`login_error=no_profile`) rather than auto-creating a blank account - see
"Admin-only profile creation" below for the full flow.

The very first admin is bootstrapped via `scripts/make_admin.py` (a
one-time, manually-run script - see `SETUP.md`), since an admin can't be
created by an admin before one exists.

## Access rules

Visibility is scoped strictly to a user's own reporting branch, walked
**down** from themselves via `reports_to_id` - never sideways, never up,
however many levels deep that branch goes:

- Someone at the top of their own branch (`reports_to_id IS NULL`) sees
  their own data plus everyone below them, at any depth.
- Anyone in the middle of a branch sees their own data plus everyone
  below *them*, but nothing above or to the side (no peers, no manager,
  no other branch).
- Someone with nobody reporting to them sees only their own data.

## What "data" means here, and where it lives

This app's sales data (`data/*.xlsx`) is company-wide monthly report
files, not records individual users create - there's no salesperson/rep
column in the schema. So "a user's data" is defined as **the report files
they uploaded**, and ownership of a file is determined by **which folder
it's physically sitting in** - not a database table. `data/` has two parts:

- **Legacy company-wide files** stay directly in `data/` - the original
  monthly exports that predate per-employee folders entirely (see
  "Unattributed data" below). Nobody "owns" these; they're not per-employee.
- **Per-employee uploads** live under `data/employees/<employee name>/` -
  one subfolder per person, created automatically the first time they
  upload. `POST /api/upload` writes new files here
  (`employee_folder_name()` in `backend/access_control.py`, sanitizing the
  display name for Windows); the 7 files uploaded while building/testing
  this feature were moved into their matching folders by hand as a
  one-time migration.

`get_accessible_filenames()` (below) reads these folders directly, fresh,
on every request - there's no `file_uploads`-style database table
recording who owns what; the folder location *is* that record. The one
thing that still comes from the database is the **reporting hierarchy**
(who reports to whom), since that relationship has no filesystem
representation - `backend/db.py`'s `users` table, `reports_to_id` column.
A small `file_uploads` table still exists purely as an upload-time
timestamp log (who uploaded something and when), but nothing here reads
it to make an access decision.

`src/ingest.py`'s `load_all()` searches the whole `data/` tree recursively
(`rglob`, not `glob`), so both legacy and per-employee files are found
regardless of nesting. **Canonical filenames must stay unique across the
WHOLE tree, not just within one folder** - `source_file` (used for RBAC
scoping) is keyed by filename alone, with no path component, so two
different employees' files for the same
calendar month can't both be named `Sale_Report_FMO-<Mon>-<Year>.xlsx`
even in different folders, or their rows would become indistinguishable
by owner despite the files sitting in different places. `_find_existing_path()`
and `_find_free_path_globally()` in `backend/main.py` check the whole
tree, not one folder, for exactly this reason - a bug caught and fixed
while building the folder reorganization: an earlier version of "Keep
Both" checked uniqueness only within the uploader's own folder, which let
two identically-named files coexist on disk while their (at the time,
database-driven) attribution silently collided onto whichever was written
last.

**Real Windows/NTFS folder permissions are a separate, complementary
layer, not part of the app.** `deploy/setup-folder-permissions.ps1` sets
up per-employee local Windows accounts and folder permissions for people
who browse `data/` directly (file share, RDP, etc.) rather than through
the app - the chat app itself never checks NTFS permissions, and this
script is deliberately not run automatically: creating login-capable
local Windows accounts and changing a server's folder permissions is a
real, hard-to-reverse change to its security surface, done once by
whoever administers the machine.

## `get_accessible_user_ids` / `get_accessible_filenames` and how they're used

`backend/access_control.py`:

- **`get_accessible_user_ids(user_row) -> set[int]`** - self, plus every
  user reachable by walking down `reports_to_id` in the database (not
  just direct reports - it walks the whole branch, however deep). Someone
  with nobody reporting to them gets back just `{self}`, with no role
  check involved at all. This is the one place the reporting hierarchy is
  consulted.
- **`employee_folder_name(user_row) -> str`** - the single definition of
  "this user's folder name," used both when writing a new upload and when
  reading who owns what - keeping the write path and read path in
  agreement is what makes the folder trustworthy as a source of truth
  instead of two things that could drift apart.
- **`get_accessible_filenames(user_row, data_dir) -> set[str]`** - turns
  the accessible user-id set into actual filenames by listing each
  accessible employee's folder directly off disk (plus the legacy
  top-level files, visible only to someone at the top of their own branch
  - see "Unattributed data" below). No caching, no database lookup for
  ownership - just a fresh directory listing per call.
- **`find_owning_employee_folder(filename, data_dir) -> str | None`** -
  the same folder-location lookup, used by the replace-permission check
  instead of a database query.
- **`require_admin`** - a FastAPI dependency that 403s any request from a
  user who isn't an admin. Used by every endpoint in `backend/admin.py` -
  the only place profiles get created (see "Admin-only profile creation"
  below).

## Admin-only profile creation

There is no self-registration - every profile is created by an admin and
always linked to a real Microsoft 365 account:

- **`POST /admin/profiles`** (`backend/admin.py`, admin-only) - takes just
  an email. `backend/graph_client.py` (read-only Graph calls, never
  writes to Entra ID) looks up that person's real display name and
  manager. If the manager doesn't have a profile yet, `resolve_chain`
  walks further up the real chain, collecting every missing ancestor,
  until it reaches someone who already has a profile or the real top of
  the org (no manager set). `materialize_chain` then creates/updates
  every discovered person top-down, so a parent always exists before a
  child references it via `reports_to_id`.
- **`GET /admin/profiles`** - lists every profile (name, email,
  `reports_to_id`, `is_admin`) for the admin UI's org-tree view.
- **`backend/db.py`'s `upsert_profile`** never touches `is_admin` on
  conflict (only gets its default of 0 on INSERT) - re-running a profile
  creation, or auto-creating an ancestor who happens to already be an
  admin, can never silently strip admin rights. The only way to grant or
  revoke admin rights is `set_admin(email, bool)`, called explicitly.
- **Bootstrapping the first admin**: `scripts/make_admin.py <email>` - a
  one-time, manually-run script (same pattern as
  `scripts/bulk_import_users.py` and
  `deploy/setup-folder-permissions.ps1`) that does the same chain
  resolution an in-app creation would, then grants admin rights. Needed
  because an admin can't be created by an admin before one exists.
- **Login enforcement**: `backend/auth.py`'s SSO `callback()` looks up
  the signed-in email and rejects the login (`login_error=no_profile`)
  if no profile exists, instead of auto-creating a blank one. This is the
  actual point where "no self-service account creation" is enforced.

Every relevant endpoint in `backend/main.py` filters through these before
touching data - **enforcement is server-side only**, the frontend never
decides what's visible:

| Endpoint | Enforcement |
|---|---|
| `GET /api/stats` | Row/month/category counts computed from `_scoped_data(user)`, not the full dataset. |
| `POST /api/chat` | The RAG chunk index is built ONLY from `_scoped_data(user)`'s filtered DataFrame - the LLM never sees, and the code never compares against, anything outside it, for any reason - see "Queries never reference data outside the asker's scope" below. |
| `POST /api/upload` | New file written to `data/employees/<uploader's folder>/` - the folder placement itself is the access grant, no separate database record needed. |
| `POST /api/upload/resolve` (`action=replace`) | `_ensure_can_replace_file` 403s if the file being overwritten sits in a folder outside the caller's accessible set - prevents one branch destroying another's data by uploading a file for the same month. |

There's no per-user "fetch record by ID" endpoint in this app today (no
individual sales rows are addressable), so the escalation surface is
narrower than a typical CRUD API - but if one is added later, it must
check the target id against `get_accessible_user_ids(current_user)` and
403 otherwise, the same way `_ensure_can_replace_file` does for files.

## Edge cases

- **Leaf node (nobody reports to them)**: `get_accessible_user_ids`
  returns `{self}` - no special-casing needed, it falls out of the walk
  naturally.
- **Reporting-structure or folder changes**: nothing here is cached.
  Every request re-reads `reports_to_id` from the database and re-lists
  the relevant folders fresh, so a reassignment or moving/adding a file
  takes effect on their very next request - no invalidation step
  required. (See "Performance & caching" below for the one thing that
  *is* cached, and why it's still always correct.)
- **Deleted or unassigned manager**: there's no delete-user endpoint in the
  app yet, but if a row were ever removed directly from the database, any
  user whose `reports_to_id` pointed at it becomes an orphan. This is
  **safe by construction, not by special-case code**: `get_accessible_user_ids`
  only ever walks *downward* from the current user, so a dangling
  `reports_to_id` on an ancestor is simply never followed - it can only
  shrink what's visible (the orphan's own branch stays intact, but nobody
  above them can see it anymore), never leak data to the wrong person.
  Fixing an orphaned branch means an admin creating/re-linking a profile
  for the missing manager (`POST /admin/profiles` re-resolves and
  re-links automatically from the real M365 chain).
- **Unattributed (legacy) data**: files sitting directly in `data/` (not
  under any `data/employees/<name>/` folder) predate per-employee folders
  entirely. Policy: visible only to whoever is at the **top of their own
  branch** (`reports_to_id IS NULL`) - the broadest legitimate visibility
  - rather than everyone (would leak across branches) or no one (would
  silently vanish real data). To attach a legacy file to a specific
  employee, either move it into their `data/employees/<name>/` folder by
  hand, or re-upload it through the app (which writes it into the
  uploader's folder, same as any new upload).

## Performance & caching

`get_accessible_filenames()` itself is never cached - it re-lists the
relevant folders on every single call, which is what makes "reflects
folder changes live" (above) true with no invalidation logic anywhere.
Directory listings are cheap (filenames only, no file content read), so
this doesn't reintroduce the kind of cost that *is* worth caching below.

Building the embedded chunk index (`src/index.py`'s `build_index_from_df`)
*is* the expensive step, so `backend/main.py` caches one built index per
*distinct accessible-filenames set* in `_state["scoped_index_cache"]`
(keyed by a `frozenset` of filenames). This is safe to cache because the
key itself is derived fresh from the filesystem on every request - if a
reassignment or a folder change alters what a user can see, it produces a
different key, which simply misses the cache and builds a fresh index; it
never serves stale data under an unchanged key. `_refresh_state()` (called
after every successful upload) clears the whole cache outright, since a
new file changes the picture for everyone.

## Queries never reference data outside the asker's scope

`POST /api/chat` builds its retrieval index from `_scoped_data(user)`
alone, and nothing else - no step anywhere in the request compares
against, reads, or reasons about data outside that scope, **including to
decide how to respond to a question about something out of scope.** If a
question asks about something the model has no context for, it declines
because that's genuinely all it was given - not because a separate check
recognized the name and rejected it.

An earlier version worked differently: a fast pre-check
(`find_out_of_scope_entity`, since removed) matched the question's text
against known values from the *whole* dataset, so it could refuse an
out-of-scope question in ~400ms without running retrieval or generation
at all. That was faster, but it meant the server compared every question
against data outside the asker's authorization, in principle, even though
no row content was ever returned to them - only ever a "not found." This
was traded away deliberately: the property "a query is answered from
*only* the asker's own scoped data, full stop, with nothing else ever
consulted for any purpose" was judged more important than the speed of a
faster refusal. An out-of-scope question now takes the same tens of
seconds as any other question, since it runs the full pipeline scoped
only to what the asker can see - there's no longer a faster path for it.

## Upgrading an existing local database

`db/users.db` from before this feature existed has the old two-column
schema (no `role`/`reports_to_id`) and `CREATE TABLE IF NOT EXISTS` won't
alter it. If the backend errors with `no such column: role`, delete
`db/users.db` and restart - any existing local/password accounts will need
an admin to re-create their profile. Not an issue in production if RBAC
ships before the first real deployment (see `DEPLOYMENT.md`).

`is_admin` was added later, after `role`/`reports_to_id` already existed
in some databases - `backend/db.py`'s `init_db()` runs an idempotent
`ALTER TABLE users ADD COLUMN is_admin ...` (ignoring the "duplicate
column" error on a database that already has it) specifically so this one
doesn't need the same delete-and-restart treatment.

## Testing

`tests/test_access_control.py` (`python -m pytest tests/test_access_control.py -v`)
covers: a top-of-branch user seeing their whole branch, a mid-branch user
seeing only their own sub-branch (everyone above and to the side
excluded), a leaf user seeing only themselves, a chain deeper than the
old fixed 3 tiers, `require_admin` accepting/rejecting correctly, live
reassignment, an orphaned report, folder-based file scoping end-to-end
(including that moving a file between employee folders changes access on
the very next call, with no cache to invalidate), and
`find_owning_employee_folder`.

The whole folder-based rearchitecture was also verified live against the
running API and cross-checked against the exact figures established
before the change: all 7 real accounts' grand totals matched their
pre-refactor values exactly (e.g. a Senior Executive's Rs 6,500,000
unchanged), plus live tests of upload → correct folder placement,
cross-folder naming-conflict detection, cross-branch replace correctly
blocked, and "Keep Both" disambiguating globally rather than colliding
between two employees' folders.

After the out-of-scope fast-path was removed, a further live test
confirmed an out-of-scope question (an Executive asking about their
Manager's brand) still declines correctly - now taking the full pipeline
duration (~22s in testing) instead of the previous ~400ms shortcut, with
the model's response confirming it had no awareness of the out-of-scope
entity at all, not just a refusal to state its figures.
