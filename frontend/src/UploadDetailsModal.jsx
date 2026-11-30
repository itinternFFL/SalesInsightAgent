import { useState } from "react";

// Optional context collected at upload time - folded into the actual
// chunk text chat retrieves from (backend/main.py's /api/upload ->
// src/generic_index.py), not just shown in a file listing. Every field
// is skippable so this never blocks a quick upload.
export default function UploadDetailsModal({ file, busy, categories, onCancel, onConfirm }) {
  const [description, setDescription] = useState("");
  const [period, setPeriod] = useState("");
  const [category, setCategory] = useState("");

  if (!file) return null;

  function submit(e) {
    e.preventDefault();
    onConfirm({ description, period, category });
  }

  function skip() {
    onConfirm({ description: "", period: "", category: "" });
  }

  return (
    <div className="modal-overlay" onClick={() => !busy && onCancel()}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <h2 className="modal-title">Add details for {file.name}</h2>
        <p className="modal-subtitle">
          Optional - helps the assistant answer questions about this file more
          accurately. Skip if you're in a hurry.
        </p>
        <form onSubmit={submit}>
          <label className="modal-field">
            <span>Description</span>
            <textarea
              className="modal-textarea"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What is this file? e.g. &quot;Dairy category net sales after discounts and taxes&quot;"
              rows={3}
              disabled={busy}
            />
          </label>
          <label className="modal-field">
            <span>Time period</span>
            <input
              className="modal-input"
              type="text"
              value={period}
              onChange={(e) => setPeriod(e.target.value)}
              placeholder="e.g. April 2026, or Q1 2026"
              disabled={busy}
            />
          </label>
          <label className="modal-field">
            <span>Category</span>
            <input
              className="modal-input"
              type="text"
              list="upload-category-options"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              placeholder="e.g. Sales, Finance, HR, Policy"
              disabled={busy}
            />
            <datalist id="upload-category-options">
              {(categories || []).map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>
          </label>
          <div className="modal-actions">
            <button
              type="button"
              className="modal-btn-secondary"
              onClick={onCancel}
              disabled={busy}
            >
              Cancel
            </button>
            <button
              type="button"
              className="modal-btn-secondary"
              onClick={skip}
              disabled={busy}
            >
              Skip
            </button>
            <button type="submit" className="modal-btn-primary" disabled={busy}>
              {busy ? "Uploading..." : "Upload"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
