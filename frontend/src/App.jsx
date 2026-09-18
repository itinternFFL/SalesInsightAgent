import { useEffect, useState } from "react";
import "./App.css";
import AdminPanel from "./AdminPanel.jsx";
import ChatView from "./ChatView.jsx";
import DataPage from "./DataPage.jsx";
import Login from "./Login.jsx";
import Sidebar from "./Sidebar.jsx";

// Empty string -> relative paths, routed through the Vite dev proxy
// locally (see vite.config.js) so the auth cookie is same-origin. Set
// VITE_API_BASE to the real backend URL for production.
const API_BASE = import.meta.env.VITE_API_BASE || "";

export default function App() {
  // undefined = still checking; null = not signed in; object = signed in.
  const [user, setUser] = useState(undefined);
  const [page, setPage] = useState("chat"); // "chat" | "data" | "admin"

  useEffect(() => {
    fetch(`${API_BASE}/api/me`, { credentials: "include" })
      .then((res) => (res.ok ? res.json() : Promise.reject()))
      .then(setUser)
      .catch(() => setUser(null));
  }, []);

  async function handleSignOut() {
    try {
      await fetch(`${API_BASE}/auth/logout`, {
        method: "POST",
        credentials: "include",
      });
    } catch {
      // Sign out locally regardless - the session cookie may already be gone.
    }
    setUser(null);
    setPage("chat");
  }

  function handleSessionExpired() {
    setUser(null);
  }

  if (user === undefined) {
    return <div className="page" />; // brief blank frame while /api/me resolves
  }

  if (user === null) {
    return <Login />;
  }

  // A non-admin who was on the Admin page (e.g. an admin demoted
  // themselves) shouldn't get stuck rendering a page they no longer have
  // access to.
  const activePage = page === "admin" && !user.is_admin ? "chat" : page;

  return (
    <div className="page app-shell">
      <div className="backdrop">
        <div className="backdrop-blob one" />
        <div className="backdrop-blob two" />
        <div className="backdrop-blob three" />
      </div>

      <Sidebar page={activePage} onNavigate={setPage} user={user} onSignOut={handleSignOut} />

      <div className="app-content">
        {activePage === "chat" && <ChatView onSessionExpired={handleSessionExpired} />}
        {activePage === "data" && <DataPage onSessionExpired={handleSessionExpired} />}
        {activePage === "admin" && <AdminPanel user={user} />}
      </div>
    </div>
  );
}
