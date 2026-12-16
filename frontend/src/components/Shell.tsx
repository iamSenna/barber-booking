import { useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";

import { useSession } from "../auth/session-context";
import { useTenant } from "../tenant/tenant-context";

export function Shell({ children }: { children: ReactNode }) {
  const tenant = useTenant();
  const { user, logout } = useSession();
  const onPainel = useLocation().pathname.startsWith("/painel");
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  const name = tenant.status === "tenant" ? tenant.tenant.name : "Agendamento";
  const staff = user?.role === "professional" || user?.role === "owner";

  async function onLogout() {
    setLeaving(true);
    setLogoutError(null);
    const message = await logout();
    setLeaving(false);
    if (message) setLogoutError(message);
  }

  return (
    <div className="shell">
      <header className="shell__header">
        <Link to="/" className="shell__brand">
          {name}
        </Link>
        <nav className="shell__nav" aria-label="Principal">
          {tenant.status === "tenant" && tenant.tenant.customer_verification && !staff && <NavLink to="/meus-horarios">Meus horários</NavLink>}
          {staff && <NavLink to="/painel">Painel</NavLink>}
          {user && !onPainel && (
            <button
              type="button"
              className="button button--ghost"
              disabled={leaving}
              onClick={() => void onLogout()}
            >
              {leaving ? "Saindo…" : "Sair"}
            </button>
          )}
        </nav>
      </header>
      <main className="shell__main">
        {logoutError && (
          <p className="alert" role="alert">
            {logoutError}
          </p>
        )}
        {children}
      </main>
    </div>
  );
}
