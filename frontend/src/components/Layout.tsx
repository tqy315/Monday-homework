import { NavLink, Outlet } from "react-router-dom";
import {
  Bookmark,
  Compass,
  Route,
  Sparkles,
} from "lucide-react";

const links = [
  { to: "/explore", label: "探索", icon: Compass },
  { to: "/itinerary", label: "行程", icon: Route },
  { to: "/agents", label: "Agent", icon: Sparkles },
  { to: "/collection", label: "收藏", icon: Bookmark },
];

export function Layout() {
  return (
    <div className="app-shell">
      <header className="topbar">
        <NavLink className="brand" to="/">
          <span className="brand-mark">C</span> CITY QUEST
        </NavLink>
        <nav className="main-nav">
          {links.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              title={label}
              aria-label={label}
              className={({ isActive }) =>
                `nav-link${isActive ? " active" : ""}`
              }
            >
              <Icon size={16} />
              {label}
            </NavLink>
          ))}
        </nav>
      </header>
      <main className="main-content">
        <Outlet />
      </main>
    </div>
  );
}

export function PageTitle({
  eyebrow,
  title,
  description,
  action,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="page-heading">
      <div>
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {action && <div className="heading-action">{action}</div>}
    </div>
  );
}

export function Card({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return <section className={`card ${className}`}>{children}</section>;
}

export function StatusPill({
  children,
  kind = "neutral",
}: {
  children: React.ReactNode;
  kind?: "neutral" | "success" | "warning" | "error" | "mock";
}) {
  return <span className={`status-pill ${kind}`}>{children}</span>;
}

export function EmptyState({
  title,
  detail,
}: {
  title: string;
  detail: string;
}) {
  return (
    <div className="empty-state">
      <span className="empty-dot" />
      <strong>{title}</strong>
      <p>{detail}</p>
    </div>
  );
}
