# Microsoft SSO Setup

The app code is ready; this covers the part only your organization's
Microsoft admin side can do - registering the app in Entra ID (Azure AD)
and getting the values the backend needs. You'll likely need Application
Administrator (or Global Administrator) rights in your organization's
tenant to do this - if you don't have that, your IT admin does.

## 1. Register the app

1. Go to **entra.microsoft.com** (or **portal.azure.com** -> Microsoft
   Entra ID) and sign in with your organization account.
2. **App registrations** (left sidebar, under "Manage") -> **New registration**.
3. Name it something like `Fauji Food Vertical AI Brain`.
4. Under **Supported account types**, choose **Accounts in this
   organizational directory only (Single tenant)** - this is what
   restricts sign-in to your organization; personal Microsoft accounts and
   other organizations' accounts are rejected by Microsoft's login page
   itself before the app code even runs.
5. Leave **Redirect URI** blank here - it's added in step 2.
6. Click **Register**.

## 2. Add the redirect URI

1. On the app's page, go to **Authentication** (left sidebar).
2. **Add a platform** -> **Web**.
3. Redirect URI: for local development, enter
   `http://localhost:8001/auth/callback` exactly. Add your production
   backend's callback URL too once you have it (e.g.
   `https://api.yourdomain.com/auth/callback`) - you can list both at once,
   local dev and production don't need separate app registrations.
4. Save.

This must match `MS_REDIRECT_URI` in your `.env` / server env file
**exactly**, including the scheme (`http`/`https`) and no trailing slash -
Microsoft rejects the callback otherwise.

## 3. Create a client secret

1. **Certificates & secrets** (left sidebar) -> **Client secrets** tab ->
   **New client secret**.
2. Give it a description and an expiry (Microsoft caps this - 6/12/24
   months; you'll need to rotate it before it expires).
3. Click **Add**, then **immediately copy the "Value" column** - this is
   `MS_CLIENT_SECRET`. It's only shown once; if you navigate away before
   copying it, you'll need to create a new secret.

## 4. Add the API permission

1. **API permissions** (left sidebar) -> **Add a permission** ->
   **Microsoft Graph** -> **Delegated permissions**.
2. Search for and check **User.Read** (this is usually already added by
   default when you register an app - if so, nothing to do here).
3. `openid`, `profile`, and `email` don't need to be added explicitly -
   MSAL requests them automatically as part of every sign-in.

No admin consent button-click is needed for `User.Read` alone - it's a
permission users can consent to for themselves on first sign-in.

## 5. Find your IDs

Both are on the app's **Overview** page:
- **Application (client) ID** -> this is `MS_CLIENT_ID`.
- **Directory (tenant) ID** -> this is `MS_TENANT_ID`.

## 6. Set the environment variables

**Local development**: copy `.env.example` to `.env` in the project root
and fill in the five values above, plus generate a `SESSION_SECRET_KEY`:
```
python -c "import secrets; print(secrets.token_hex(32))"
```
`backend/main.py` loads `.env` automatically (via `python-dotenv`) - no
need to export anything manually. Leave `APP_ENV=development`.

**Production**: follow `DEPLOYMENT.md` Part B as normal, but before
starting the systemd service, fill in `/etc/sales-agent/backend.env` using
`deploy/backend.env.example` as the template - same values, but:
- `MS_REDIRECT_URI` and `FRONTEND_URL` point at your real domains, not
  localhost.
- `APP_ENV=production` - this switches the session cookie to
  `SameSite=None; Secure`, which is required once the frontend (Vercel)
  and backend are on different domains, but only works over HTTPS (already
  covered by the nginx/certbot steps in `DEPLOYMENT.md`).
- Use a **different** `SESSION_SECRET_KEY` than local dev, generated the
  same way.

## Restart after any env change

The backend only reads these at startup: restart the service
(`sudo systemctl restart sales-agent-backend` in production, or just
re-run uvicorn locally) after editing the env file.

## Email/password sign-in (alternative to Microsoft SSO)

The login page also offers a plain email + password option, for anyone who
doesn't have (or doesn't want to use) a Microsoft account tied to the
tenant. It's a second door into the same app, not a fallback within the
Microsoft flow - and, like every other path into the app, it only signs
in to a profile an admin already created (see "Bulk-importing employees"
below and `POST /admin/profiles`). There is no self-registration form
anywhere - an admin-created profile has no password by default, so
getting a password onto it today means setting `password_hash` directly
in `db/users.db` (bcrypt-hashed) until an in-app "set password" flow is
built.

Accounts are stored in a local SQLite database at `db/users.db` (created
automatically on first backend start) - passwords are hashed with bcrypt,
never stored in plain text, and the file is gitignored.

## Bulk-importing employees

Instead of waiting for each person to sign in and self-register their
role/manager, you can pre-populate accounts and reporting lines for
everyone up front using `scripts/bulk_import_users.py`. Both the role
tier AND who-reports-to-whom come entirely from an admin-maintained CSV
you write - the script only calls Microsoft Graph to read each person's
real display name (so you don't have to type it), it never reads or
writes Entra ID's actual "Manager" field. That means this script makes
**no changes to your organization's real directory** - everything it
creates lives only in this app's own local database. This is a manual
script you run from the server, not something wired into the app itself
- see the script's own docstring and `ACCESS-CONTROL.md` for why.

1. **Add one more API permission** to the same app registration from
   "Register the app" above:
   - **API permissions** -> **Add a permission** -> **Microsoft Graph** ->
     **Application permissions** (not Delegated this time) -> search for
     and check **User.Read.All**.
   - Click **Grant admin consent for `<your org>`** (button just above the
     permissions list) - this one needs an admin to approve it up front,
     unlike the sign-in-only `User.Read` permission, because it lets the
     app read the whole directory rather than just the signed-in user's
     own profile. It's still read-only, though - this script never writes
     to Entra ID.
2. **Create your CSV**: copy `employee_roles.csv.example` to
   `employee_roles.csv` in the project root and list each employee's
   email, role tier (`manager` / `senior_executive` / `executive`), and
   - for anyone who isn't a manager - the email of the person they report
   to (who must also have their own row in this same CSV). You're writing
   out the actual reporting lines yourself here, since they're not being
   read from anywhere else. `employee_roles.csv` is gitignored (real
   names/emails).
3. **Run it**:
   ```
   venv\Scripts\activate
   python scripts\bulk_import_users.py employee_roles.csv
   ```
   It prints `CREATED` / `UPDATED` / `SKIPPED: <reason>` per row (a row is
   skipped, never guessed, if Graph can't find that person, or if the
   person named in `reports_to_email` doesn't have the expected role tier
   one level up) plus a final count.
4. **Re-run any time** the org changes (new hire, reassignment, role
   change) - just update the CSV and run the same command again; existing
   accounts are updated in place by email, never duplicated.

Everyone imported this way still signs in via Microsoft SSO as normal
(no password is set) - the only difference is their first login goes
straight into the app instead of stopping at "complete your profile,"
since their role and manager are already known.

## Optional: restrict to a specific group, not just the tenant

The app currently allows anyone in your organization's tenant to sign in.
To narrow that to specific approved people/groups:

1. In Entra ID, go to **Groups** -> **New group**, create a security
   group (e.g. "Fauji Food Vertical AI Brain Users"), and add the approved members.
2. Go to **Enterprise applications** (not "App registrations" - it's a
   different blade) -> find this app -> **Properties** -> set
   **Assignment required?** to **Yes** -> save.
3. Still on the Enterprise application, go to **Users and groups** ->
   **Add user/group** -> assign the security group you created. Only
   assigned users/groups can now sign in at all - Microsoft rejects
   everyone else before your app's code runs, same mechanism as the tenant
   restriction.

This is entirely configured on the Microsoft side - no code change is
needed for this option, since Microsoft itself blocks the sign-in attempt.
If you want the app to *also* show different content per group (not just
gate all-or-nothing access), that needs actual code changes (reading group
claims from the token) - ask if you want that built.
