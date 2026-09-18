import { useEffect, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE || "";

// Admin-only screen for creating, editing, and removing profiles linked to
// real Microsoft 365 accounts - the only way a profile gets created in this
// app now (see backend/admin.py). Manager/reporting-line info is never
// typed here at creation time; it's pulled from Entra ID and, if needed,
// the whole missing chain above the person is auto-created too - the
// response lists everything that happened so the admin can see exactly
// what got added, not just the one they typed. Editing afterwards only
// allows fixing reports_to_id and admin rights by hand - the name keeps
// re-syncing from Graph, since it's real identity data, not admin-owned.
export default function AdminPanel({ user }) {
  const [email, setEmail] = useState("");
  const [grantAdmin, setGrantAdmin] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [lastResult, setLastResult] = useState(null);
  const [profiles, setProfiles] = useState(null);
  const [editingId, setEditingId] = useState(null);
  const [editReportsTo, setEditReportsTo] = useState("");
  const [editIsAdmin, setEditIsAdmin] = useState(false);
  const [rowBusy, setRowBusy] = useState(null);

  function loadProfiles() {
    fetch(`${API_BASE}/admin/profiles`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setProfiles)
      .catch(() => {});
  }

  useEffect(() => {
    loadProfiles();
  }, []);

  async function handleSubmit(e) {
    e.preventDefault();
    setError(null);
    setLastResult(null);
    setSubmitting(true);
    try {
      const res = await fetch(`${API_BASE}/admin/profiles`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email: email.trim(), is_admin: grantAdmin }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
      setLastResult(data);
      setEmail("");
      setGrantAdmin(false);
      loadProfiles();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  function startEdit(p) {
    setEditingId(p.id);
    setEditReportsTo(p.reports_to_id ?? "");
    setEditIsAdmin(!!p.is_admin);
  }

  async function saveEdit(id) {
    setRowBusy(id);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/admin/profiles/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          reports_to_id: editReportsTo === "" ? null : Number(editReportsTo),
          is_admin: editIsAdmin,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not save changes.");
      setEditingId(null);
      loadProfiles();
    } catch (err) {
      setError(err.message);
    } finally {
      setRowBusy(null);
    }
  }

  async function handleDelete(p) {
    const warning =
      `Delete ${p.name}? This removes their app access.` +
      (p.own_file_count > 0
        ? ` ${p.own_file_count} uploaded file(s) will remain on disk, unowned until reassigned.`
        : "") +
      (p.direct_report_count > 0
        ? ` ${p.direct_report_count} direct report(s) will become invisible to anyone above them until reassigned.`
        : "");
    if (!window.confirm(warning)) return;

    setRowBusy(p.id);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/admin/profiles/${p.id}`, {
        method: "DELETE",
        credentials: "include",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Could not delete this profile.");
      loadProfiles();
    } catch (err) {
      setError(err.message);
    } finally {
      setRowBusy(null);
    }
  }

  const nameById = Object.fromEntries((profiles || []).map((p) => [p.id, p.name]));

  return (
    <div className="content-page">
      <div className="topbar">
        <h1 className="title">Admin</h1>
      </div>

      <div className="admin-page">
        <p className="login-subtitle">
          Create a profile linked to a real Microsoft 365 account. Their manager
          (and, if needed, every manager above them who doesn't have a profile
          yet) is pulled automatically from your company directory - you never
          have to set a reporting line by hand.
        </p>

        <form className="login-form admin-create-form" onSubmit={handleSubmit}>
          <input
            type="email"
            placeholder="person@faujifoods.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className="login-input"
          />
          <label className="admin-checkbox-row">
            <input
              type="checkbox"
              checked={grantAdmin}
              onChange={(e) => setGrantAdmin(e.target.checked)}
            />
            Also make this person an admin
          </label>
          <button type="submit" className="login-submit-btn" disabled={submitting || !email.trim()}>
            {submitting ? "Creating..." : "Create profile"}
          </button>
        </form>

        {error && <div className="login-error">{error}</div>}

        {lastResult && (
          <div className="admin-result">
            {lastResult.length === 0 ? (
              <p>No changes - that profile already existed.</p>
            ) : (
              <>
                <p>
                  {lastResult.length === 1
                    ? "Profile created/updated:"
                    : `Profile created, plus ${lastResult.length - 1} missing manager(s) above them:`}
                </p>
                <ul>
                  {lastResult.map((r) => (
                    <li key={r.email}>
                      {r.name} ({r.email})
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        )}

        <div className="admin-panel-list">
          <h2 className="admin-panel-subtitle">All profiles</h2>
          {profiles === null ? (
            <p className="sidebar-empty">Loading...</p>
          ) : (
            <table className="admin-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Email</th>
                  <th>Reports to</th>
                  <th>Admin</th>
                  <th>Own files</th>
                  <th>Direct reports</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {profiles.map((p) => (
                  <tr key={p.id}>
                    {editingId === p.id ? (
                      <>
                        <td>{p.name}</td>
                        <td>{p.email}</td>
                        <td>
                          <select
                            className="login-input admin-edit-select"
                            value={editReportsTo}
                            onChange={(e) => setEditReportsTo(e.target.value)}
                          >
                            <option value="">(top of chain)</option>
                            {profiles
                              .filter((other) => other.id !== p.id)
                              .map((other) => (
                                <option key={other.id} value={other.id}>
                                  {other.name}
                                </option>
                              ))}
                          </select>
                        </td>
                        <td>
                          <input
                            type="checkbox"
                            checked={editIsAdmin}
                            onChange={(e) => setEditIsAdmin(e.target.checked)}
                          />
                        </td>
                        <td>{p.own_file_count}</td>
                        <td>{p.direct_report_count}</td>
                        <td className="admin-row-actions">
                          <button
                            className="login-submit-btn"
                            onClick={() => saveEdit(p.id)}
                            disabled={rowBusy === p.id}
                          >
                            Save
                          </button>
                          <button className="sidebar-signout" onClick={() => setEditingId(null)}>
                            Cancel
                          </button>
                        </td>
                      </>
                    ) : (
                      <>
                        <td>{p.name}</td>
                        <td>{p.email}</td>
                        <td>{p.reports_to_id ? nameById[p.reports_to_id] || p.reports_to_id : "-"}</td>
                        <td>{p.is_admin ? "Yes" : ""}</td>
                        <td>{p.own_file_count}</td>
                        <td>{p.direct_report_count}</td>
                        <td className="admin-row-actions">
                          <button className="sidebar-signout" onClick={() => startEdit(p)}>
                            Edit
                          </button>
                          <button
                            className="sidebar-signout"
                            onClick={() => handleDelete(p)}
                            disabled={rowBusy === p.id}
                          >
                            Delete
                          </button>
                        </td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
