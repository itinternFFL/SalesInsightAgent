import { useEffect, useRef, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE || "";

function formatRs(n) {
  return `Rs ${Math.round(n).toLocaleString()}`;
}

// Per-user data-folder management: own folder gets full management
// (upload/replace/delete), reportees' folders (and the legacy/unattributed
// entry, if visible) are read-only - see backend/data_files.py and
// ACCESS-CONTROL.md. The "your accessible dataset" summary at the top is
// the same info the old right-side "Dataset" panel showed (GET /api/stats,
// unchanged), just relocated here now that the app has real pages.
export default function DataPage({ onSessionExpired }) {
  const [stats, setStats] = useState(null);
  const [scope, setScope] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [folder, setFolder] = useState(null); // {can_edit, files}
  const [pendingUpload, setPendingUpload] = useState(null); // {message, actions, upload_id}
  const [banner, setBanner] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileInputRef = useRef(null);

  function checkAuth(res) {
    if (res.status === 401) {
      onSessionExpired();
      throw new Error("Your session expired - please sign in again.");
    }
    if (!res.ok) throw new Error(`Request failed (${res.status})`);
  }

  function loadStats() {
    fetch(`${API_BASE}/api/stats`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setStats)
      .catch(() => {});
  }

  function loadScope() {
    fetch(`${API_BASE}/api/data/scope`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then((data) => {
        setScope(data);
        setSelectedId((current) => current ?? data[0]?.id ?? null);
      })
      .catch(() => {});
  }

  function loadFolder(id) {
    if (id === null || id === undefined) return;
    fetch(`${API_BASE}/api/data/${id}/files`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setFolder)
      .catch(() => setFolder(null));
  }

  useEffect(() => {
    loadStats();
    loadScope();
  }, []);

  useEffect(() => {
    loadFolder(selectedId);
  }, [selectedId]);

  async function handleUpload(file) {
    setBusy(true);
    setBanner(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`${API_BASE}/api/upload`, {
        method: "POST",
        credentials: "include",
        body: formData,
      });
      checkAuth(res);
      const data = await res.json();
      if (data.status === "saved") {
        setBanner({ kind: "ok", text: "File saved." });
        loadFolder(selectedId);
        loadStats();
      } else if (data.status === "needs_confirmation") {
        setPendingUpload(data);
      } else {
        setBanner({ kind: "error", text: data.message || "Upload failed." });
      }
    } catch (err) {
      setBanner({ kind: "error", text: err.message || "Upload failed." });
    } finally {
      setBusy(false);
    }
  }

  async function resolvePendingUpload(action) {
    if (!pendingUpload) return;
    setBusy(true);
    try {
      const res = await fetch(`${API_BASE}/api/upload/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ upload_id: pendingUpload.upload_id, action }),
      });
      checkAuth(res);
      const data = await res.json();
      setBanner({ kind: data.status === "saved" ? "ok" : "error", text: data.summary || data.message });
      if (data.status === "saved") {
        loadFolder(selectedId);
        loadStats();
      }
    } catch (err) {
      setBanner({ kind: "error", text: err.message || "Could not resolve the upload." });
    } finally {
      setPendingUpload(null);
      setBusy(false);
    }
  }

  async function handleDelete(filename) {
    if (!window.confirm(`Delete ${filename}? This can't be undone.`)) return;
    setBusy(true);
    setBanner(null);
    try {
      const res = await fetch(`${API_BASE}/api/data/files/${encodeURIComponent(filename)}`, {
        method: "DELETE",
        credentials: "include",
      });
      checkAuth(res);
      setBanner({ kind: "ok", text: `${filename} deleted.` });
      loadFolder(selectedId);
      loadStats();
    } catch (err) {
      setBanner({ kind: "error", text: err.message || "Could not delete the file." });
    } finally {
      setBusy(false);
    }
  }

  function handleFileInputChange(e) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) handleUpload(file);
  }

  const own = scope?.find((s) => s.can_edit) || null;
  const team = scope?.filter((s) => !s.can_edit) || [];
  const range =
    stats && stats.months.length > 0
      ? `${stats.months[0]} to ${stats.months[stats.months.length - 1]}`
      : "";

  return (
    <div className="content-page">
      <div className="topbar">
        <h1 className="title">Data</h1>
      </div>

      <div className="data-page">
        {stats && (
          <div className="data-summary-card">
            <div className="sidebar-stat">
              <span className="sidebar-stat-label">Transactions</span>
              <span className="sidebar-stat-value">{stats.rows.toLocaleString()}</span>
            </div>
            <div className="sidebar-stat">
              <span className="sidebar-stat-label">Date range</span>
              <span className="sidebar-stat-value">{range}</span>
            </div>
            <div className="sidebar-stat">
              <span className="sidebar-stat-label">Categories</span>
              <span className="sidebar-stat-value">{stats.categories.join(", ")}</span>
            </div>
            <div className="sidebar-stat">
              <span className="sidebar-stat-label">Model</span>
              <span className="sidebar-stat-value">{stats.model}</span>
            </div>
          </div>
        )}

        <div className="data-layout">
          <div className="data-folder-list">
            {own && (
              <>
                <div className="data-folder-heading">My Data</div>
                <button
                  className={`data-folder-btn ${selectedId === own.id ? "active" : ""}`}
                  onClick={() => setSelectedId(own.id)}
                >
                  {own.name}
                </button>
              </>
            )}
            {team.length > 0 && (
              <>
                <div className="data-folder-heading">Team</div>
                {team.map((s) => (
                  <button
                    key={s.id}
                    className={`data-folder-btn ${selectedId === s.id ? "active" : ""}`}
                    onClick={() => setSelectedId(s.id)}
                  >
                    {s.name}
                  </button>
                ))}
              </>
            )}
          </div>

          <div className="data-files-panel">
            {folder?.can_edit && (
              <div className="data-files-actions">
                <input
                  type="file"
                  ref={fileInputRef}
                  accept=".xlsx,.pdf,.docx"
                  onChange={handleFileInputChange}
                  hidden
                />
                <button
                  type="button"
                  className="login-submit-btn"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy}
                >
                  Upload report
                </button>
              </div>
            )}

            {banner && <div className={banner.kind === "ok" ? "admin-result" : "login-error"}>{banner.text}</div>}

            {pendingUpload && (
              <div className="admin-result">
                <p>{pendingUpload.message}</p>
                <div className="message-actions">
                  {pendingUpload.actions.map((a) => (
                    <button
                      key={a.value}
                      className="message-action-btn"
                      onClick={() => resolvePendingUpload(a.value)}
                      disabled={busy}
                    >
                      {a.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {folder === null ? (
              <p className="sidebar-empty">Loading...</p>
            ) : folder.files.length === 0 ? (
              <p className="sidebar-empty">No files in this folder.</p>
            ) : (
              <table className="admin-table">
                <thead>
                  <tr>
                    <th>File</th>
                    <th>Month</th>
                    <th>Sheets</th>
                    {folder.can_edit && <th></th>}
                  </tr>
                </thead>
                <tbody>
                  {folder.files.map((f) => (
                    <tr key={f.filename}>
                      <td>{f.filename}</td>
                      <td>{f.month || "-"}</td>
                      <td>
                        {f.sheets.map((s) => (
                          <div key={s.name}>
                            {s.name}: {s.rows.toLocaleString()} rows, {formatRs(s.net_sale_total)}
                          </div>
                        ))}
                      </td>
                      {folder.can_edit && (
                        <td>
                          <button
                            className="sidebar-signout"
                            onClick={() => handleDelete(f.filename)}
                            disabled={busy}
                          >
                            Delete
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
