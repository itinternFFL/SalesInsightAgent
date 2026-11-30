import { useEffect, useRef, useState } from "react";
import UploadDetailsModal from "./UploadDetailsModal.jsx";

const API_BASE = import.meta.env.VITE_API_BASE || "";

const EXAMPLE_QUESTIONS = [
  "What were total net sales for Cereals in April 2026?",
  "Which Dairy brand performed best in May?",
  "How did the Coated brand trend from January to June?",
  "Who were the top customers for Cereals in March?",
];

// Only **bold** needs handling (the model marks key figures this way) - a
// full markdown library would be overkill for one inline pattern.
function renderWithBold(text) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={i}>{part.slice(2, -2)}</strong>;
    }
    return <span key={i}>{part}</span>;
  });
}

function Message({ role, content }) {
  return (
    <div className={`message ${role}`}>
      <div className="message-label">{role === "user" ? "You" : "Agent"}</div>
      <div className="message-bubble">{renderWithBold(content)}</div>
    </div>
  );
}

function TypingBubble() {
  return (
    <div className="message assistant">
      <div className="message-label">Agent</div>
      <div className="message-bubble">
        <span className="typing">
          <span />
          <span />
          <span />
        </span>
      </div>
    </div>
  );
}

// The chat page - retrieval Q&A plus the "+" attach upload flow. Extracted
// out of App.jsx unchanged (just the chat-specific slice of state/handlers)
// so App.jsx can switch between this, the Data page, and the Admin panel.
export default function ChatView({ onSessionExpired }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [suggestionIndex, setSuggestionIndex] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [renamingId, setRenamingId] = useState(null);
  const [renameValue, setRenameValue] = useState("");
  const [pendingFile, setPendingFile] = useState(null);
  const [categories, setCategories] = useState([]);
  const bottomRef = useRef(null);
  const fileInputRef = useRef(null);
  const dragCounter = useRef(0);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading, uploading]);

  useEffect(() => {
    loadConversations();
    loadCategories();
  }, []);

  function loadCategories() {
    fetch(`${API_BASE}/api/data/categories`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setCategories)
      .catch(() => {});
  }

  async function loadConversations() {
    try {
      const res = await fetch(`${API_BASE}/api/conversations`, {
        credentials: "include",
      });
      if (!res.ok) return;
      setConversations(await res.json());
    } catch {
      // Chat history is a convenience, not the critical path - a failed
      // fetch here shouldn't block asking a question.
    }
  }

  async function selectConversation(id) {
    if (id === activeId) return;
    setError(null);
    setActiveId(id);
    try {
      const res = await fetch(`${API_BASE}/api/conversations/${id}/messages`, {
        credentials: "include",
      });
      checkAuth(res);
      const data = await res.json();
      setMessages(data.map((m) => ({ role: m.role, content: m.content })));
    } catch (err) {
      setError(err.message || "Could not load that conversation.");
    }
  }

  function startNewChat() {
    setActiveId(null);
    setMessages([]);
    setError(null);
  }

  async function deleteConversation(id) {
    try {
      const res = await fetch(`${API_BASE}/api/conversations/${id}`, {
        method: "DELETE",
        credentials: "include",
      });
      checkAuth(res);
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (activeId === id) startNewChat();
    } catch (err) {
      setError(err.message || "Could not delete that conversation.");
    }
  }

  function startRename(conv) {
    setRenamingId(conv.id);
    setRenameValue(conv.title);
  }

  async function commitRename(id) {
    const title = renameValue.trim();
    setRenamingId(null);
    if (!title) return;
    try {
      const res = await fetch(`${API_BASE}/api/conversations/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ title }),
      });
      checkAuth(res);
      const updated = await res.json();
      setConversations((prev) => prev.map((c) => (c.id === id ? updated : c)));
    } catch (err) {
      setError(err.message || "Could not rename that conversation.");
    }
  }

  // Session expired mid-use (e.g. the 8-hour cookie lapsed) - send the user
  // back to the login screen instead of leaving a confusing error banner up.
  function checkAuth(res) {
    if (res.status === 401) {
      onSessionExpired();
      throw new Error("Your session expired - please sign in again.");
    }
    if (!res.ok) throw new Error(`Request failed (${res.status})`);
  }

  async function sendQuestion(question) {
    const trimmed = question.trim();
    if (!trimmed || loading || uploading) return;

    setError(null);
    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: trimmed }]);
    setLoading(true);

    try {
      let conversationId = activeId;
      if (conversationId === null) {
        const title = trimmed.length > 48 ? `${trimmed.slice(0, 48)}...` : trimmed;
        const createRes = await fetch(`${API_BASE}/api/conversations`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ title }),
        });
        checkAuth(createRes);
        const created = await createRes.json();
        conversationId = created.id;
        setActiveId(conversationId);
        setConversations((prev) => [created, ...prev]);
      }

      const res = await fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ question: trimmed, conversation_id: conversationId }),
      });
      checkAuth(res);
      const data = await res.json();
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: data.answer },
      ]);
      setConversations((prev) => {
        const touched = prev.find((c) => c.id === conversationId);
        if (!touched) return prev;
        const rest = prev.filter((c) => c.id !== conversationId);
        return [{ ...touched, updated_at: new Date().toISOString() }, ...rest];
      });
    } catch (err) {
      setError(err.message || "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }

  async function uploadFile(file, details) {
    if (uploading) return;

    setError(null);
    setMessages((prev) => [
      ...prev,
      { role: "user", content: `Uploaded: ${file.name}` },
    ]);
    setUploading(true);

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

      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: data.summary || data.message },
      ]);
      if (details?.category) loadCategories();
    } catch (err) {
      setError(err.message || "Upload failed.");
    } finally {
      setUploading(false);
    }
  }

  function confirmPendingUpload(details) {
    const file = pendingFile;
    setPendingFile(null);
    if (file) uploadFile(file, details);
  }

  function handleFileInputChange(e) {
    const file = e.target.files?.[0];
    e.target.value = ""; // allow re-selecting the same file later
    if (file) setPendingFile(file);
  }

  function handleDragEnter(e) {
    e.preventDefault();
    dragCounter.current += 1;
    setDragActive(true);
  }

  function handleDragLeave(e) {
    e.preventDefault();
    dragCounter.current -= 1;
    if (dragCounter.current <= 0) setDragActive(false);
  }

  function handleDragOver(e) {
    e.preventDefault();
  }

  function handleDrop(e) {
    e.preventDefault();
    dragCounter.current = 0;
    setDragActive(false);
    const file = e.dataTransfer.files?.[0];
    if (file) setPendingFile(file);
  }

  function handleSubmit(e) {
    e.preventDefault();
    sendQuestion(input);
  }

  function advanceSuggestions() {
    setSuggestionIndex((i) => (i + 1) % EXAMPLE_QUESTIONS.length);
  }

  return (
    <div className="chat-shell">
      <div className="chat-history-sidebar">
        <button type="button" className="chat-history-new" onClick={startNewChat}>
          + New chat
        </button>
        <div className="chat-history-list">
          {conversations.length === 0 && (
            <div className="chat-history-empty">No past chats yet.</div>
          )}
          {conversations.map((c) => (
            <div
              key={c.id}
              className={`chat-history-item ${c.id === activeId ? "active" : ""}`}
              onClick={() => renamingId !== c.id && selectConversation(c.id)}
            >
              {renamingId === c.id ? (
                <input
                  className="chat-history-rename-input"
                  value={renameValue}
                  autoFocus
                  onChange={(e) => setRenameValue(e.target.value)}
                  onBlur={() => commitRename(c.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commitRename(c.id);
                    if (e.key === "Escape") setRenamingId(null);
                  }}
                  onClick={(e) => e.stopPropagation()}
                />
              ) : (
                <span className="chat-history-title">{c.title}</span>
              )}
              <div className="chat-history-actions">
                <button
                  type="button"
                  className="chat-history-action-btn"
                  aria-label="Rename conversation"
                  onClick={(e) => {
                    e.stopPropagation();
                    startRename(c);
                  }}
                >
                  &#9998;
                </button>
                <button
                  type="button"
                  className="chat-history-action-btn"
                  aria-label="Delete conversation"
                  onClick={(e) => {
                    e.stopPropagation();
                    deleteConversation(c.id);
                  }}
                >
                  &times;
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div
        className="content-page"
        onDragEnter={handleDragEnter}
        onDragLeave={handleDragLeave}
        onDragOver={handleDragOver}
        onDrop={handleDrop}
      >
        {dragActive && (
          <div className="drop-overlay">
            <div className="drop-overlay-card">Drop a sales report to add it</div>
          </div>
        )}

        <div className="topbar">
          <h1 className="title">Fauji Food Vertical AI Brain</h1>
        </div>

        <div className="main">
        <div className="messages">
          {messages.length === 0 && (
            <div className="empty-state">
              Ask a question about the sales data to get started.
            </div>
          )}
          {messages.map((m, i) => (
            <Message key={i} role={m.role} content={m.content} />
          ))}
          {(loading || uploading) && <TypingBubble />}
          <div ref={bottomRef} />
        </div>

        <div className="suggestions-row">
          <div className="suggestions-viewport">
            <button
              key={suggestionIndex}
              className="suggestion-chip"
              onClick={() => sendQuestion(EXAMPLE_QUESTIONS[suggestionIndex])}
              disabled={loading || uploading}
            >
              {EXAMPLE_QUESTIONS[suggestionIndex]}
            </button>
          </div>
          <button
            type="button"
            className="suggestions-next"
            onClick={advanceSuggestions}
            aria-label="Show next suggested question"
          >
            &#8594;
          </button>
        </div>

        <div className="suggestions-dots">
          {EXAMPLE_QUESTIONS.map((_, i) => (
            <button
              key={i}
              type="button"
              className={`suggestions-dot ${i === suggestionIndex ? "active" : ""}`}
              onClick={() => setSuggestionIndex(i)}
              aria-label={`Show suggested question ${i + 1}`}
            />
          ))}
        </div>

        <form className="composer" onSubmit={handleSubmit}>
          <div className="composer-inner">
            <input
              type="file"
              ref={fileInputRef}
              accept=".xlsx,.pdf,.docx"
              onChange={handleFileInputChange}
              hidden
            />
            <button
              type="button"
              className="composer-attach"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              aria-label="Attach a sales report file"
            >
              +
            </button>
            <input
              className="composer-input"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask about the sales data, or attach a report..."
            />
            <button
              type="submit"
              className="composer-send"
              disabled={loading || uploading || !input.trim()}
            >
              Send
            </button>
          </div>
          {error && <div className="error-banner">{error}</div>}
        </form>
      </div>
      </div>

      <UploadDetailsModal
        file={pendingFile}
        busy={uploading}
        categories={categories}
        onCancel={() => setPendingFile(null)}
        onConfirm={confirmPendingUpload}
      />
    </div>
  );
}
