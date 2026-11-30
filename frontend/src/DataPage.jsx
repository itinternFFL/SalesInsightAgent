import { useEffect, useRef, useState } from "react";
import UploadDetailsModal from "./UploadDetailsModal.jsx";

const API_BASE = import.meta.env.VITE_API_BASE || "";

function formatNumber(n) {
  return Math.round(n).toLocaleString();
}

// Per-user file management - one unified page/folder for everything
// (sales reports, finance sheets, HR documents, anything): own folder
// gets full management (upload/delete), reportees' folders (and the
// legacy/unattributed entry, if visible) are read-only - see
// backend/data_files.py and ACCESS-CONTROL.md. A file's preview shows
// its auto-detected metric totals if it's tabular, or a short text
// excerpt if it's a prose document - whichever src/generic_index.py
// actually found, not based on file extension.
export default function DataPage({ onSessionExpired }) {
  const [stats, setStats] = useState(null);
  const [scope, setScope] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [folder, setFolder] = useState(null); // {can_edit, files}
  const [banner, setBanner] = useState(null);
  const [busy, setBusy] = useState(false);
  const [pendingFile, setPendingFile] = useState(null);
  const [categories, setCategories] = useState([]);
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

  function loadCategories() {
    fetch(`${API_BASE}/api/data/categories`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setCategories)
      .catch(() => {});
  }

  useEffect(() => {
    loadStats();
    loadScope();
    loadCategories();
  }, []);

  useEffect(() => {
    loadFolder(selectedId);
  }, [selectedId]);

  async function handleUpload(file, details) {
    setBusy(true);
    setBanner(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      if (details?.description) formData.append("description", details.description);
      if (details?.period) formData.append("period", details.period);
      if (details?.category) formData.append("category", details.category);
      const res = await fetch(`${API_BASE}/api/upload`, {
        method: "POST",
        credentials: "include",
        body: formData,
      });
      checkAuth(res);
      const data = await res.json();
      if (data.status === "saved") {
        setBanner({ kind: "ok", text: data.summary || "File saved." });
        loadFolder(selectedId);
        loadStats();
        if (details?.category) loadCategories();
      } else {
        setBanner({ kind: "error", text: data.message || "Upload failed." });
      }
    } catch (err) {
      setBanner({ kind: "error", text: err.message || "Upload failed." });
    } finally {
      setBusy(false);
    }
  }

  function confirmPendingUpload(details) {
    const file = pendingFile;
    setPendingFile(null);
    if (file) handleUpload(file, details);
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
    if (file) setPendingFile(file);
  }

  const own = scope?.find((s) => s.can_edit) || null;
  const team = scope?.filter((s) => !s.can_edit) || [];

  return (
    <div className="content-page">
      <div className="topbar">
        <h1 className="title">Data</h1>
      </div>

      <div className="data-page">
        {stats && (
          <div className="data-summary-card">
            <div className="sidebar-stat">
              <span className="sidebar-stat-label">Files</span>
              <span className="sidebar-stat-value">{stats.files.toLocaleString()}</span>
            </div>
            <div className="sidebar-stat">
              <span className="sidebar-stat-label">Chunks</span>
              <span className="sidebar-stat-value">{stats.chunks.toLocaleString()}</span>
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
                  accept=".xlsx,.pdf,.docx,.txt"
                  onChange={handleFileInputChange}
                  hidden
                />
                <button
                  type="button"
                  className="login-submit-btn"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy}
                >
                  Upload file
                </button>
              </div>
            )}

            {banner && <div className={banner.kind === "ok" ? "admin-result" : "login-error"}>{banner.text}</div>}

            {folder === null ? (
              <p className="sidebar-empty">Loading...</p>
            ) : folder.files.length === 0 ? (
              <p className="sidebar-empty">No files in this folder.</p>
            ) : (
              <table className="admin-table">
                <thead>
                  <tr>
                    <th>File</th>
                    <th>Preview</th>
                    {folder.can_edit && <th></th>}
                  </tr>
                </thead>
                <tbody>
                  {folder.files.map((f) => (
                    <tr key={f.filename}>
                      <td>
                        {f.filename}
                        {f.metadata && (
                          <div className="data-file-metadata">
                            {f.metadata.category && (
                              <div>
                                <strong>Category:</strong> {f.metadata.category}
                              </div>
                            )}
                            {f.metadata.period && (
                              <div>
                                <strong>Period:</strong> {f.metadata.period}
                              </div>
                            )}
                            {f.metadata.description && <div>{f.metadata.description}</div>}
                          </div>
                        )}
                      </td>
                      <td>
                        {f.sheets ? (
                          f.sheets.map((s) => (
                            <div key={s.name}>
                              {s.name}: {s.rows.toLocaleString()} rows
                              {Object.entries(s.metrics).map(([metric, total]) => (
                                <div key={metric}>
                                  &nbsp;&nbsp;{metric}: {formatNumber(total)}
                                </div>
                              ))}
                            </div>
                          ))
                        ) : (
                          <span>{f.preview ? `${f.preview}...` : "-"}</span>
                        )}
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

      <UploadDetailsModal
        file={pendingFile}
        busy={busy}
        categories={categories}
        onCancel={() => setPendingFile(null)}
        onConfirm={confirmPendingUpload}
      />
    </div>
  );
}
