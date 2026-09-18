// Persistent left nav rail - collapsed to icons by default, expands on
// hover (pure CSS, see .nav-rail:hover in App.css) to show labels too.
// Purely presentational: App.jsx owns which page is active and switches
// content accordingly. Items are shown/hidden per the current user's
// access (Admin only appears for user.is_admin) - "access based dynamic"
// nav, not a fixed list.
const NAV_ITEMS = [
  { key: "chat", label: "Chat", icon: "\u{1F4AC}" },
  { key: "data", label: "Data", icon: "\u{1F4C1}" },
];

export default function Sidebar({ page, onNavigate, user, onSignOut }) {
  const items = user.is_admin
    ? [...NAV_ITEMS, { key: "admin", label: "Admin", icon: "\u{2699}\u{FE0F}" }]
    : NAV_ITEMS;

  return (
    <aside className="nav-rail">
      <div className="nav-rail-top">
        {items.map((item) => (
          <button
            key={item.key}
            className={`nav-item ${page === item.key ? "active" : ""}`}
            onClick={() => onNavigate(item.key)}
          >
            <span className="nav-icon" aria-hidden="true">{item.icon}</span>
            <span className="nav-label">{item.label}</span>
          </button>
        ))}
      </div>

      <div className="nav-rail-bottom">
        <div className="nav-user">
          <span className="nav-icon nav-user-avatar" aria-hidden="true">
            {user.name?.[0]?.toUpperCase() || "?"}
          </span>
          <span className="nav-label nav-user-info">
            <span className="nav-user-name">{user.name}</span>
            <span className="nav-user-email">{user.email}</span>
          </span>
        </div>
        <button className="nav-item nav-signout" onClick={onSignOut}>
          <span className="nav-icon" aria-hidden="true">{"\u{1F6AA}"}</span>
          <span className="nav-label">Sign out</span>
        </button>
      </div>
    </aside>
  );
}
