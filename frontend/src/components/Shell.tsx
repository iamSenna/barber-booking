import type { ReactNode } from "react";
import { Link, NavLink } from "react-router";

import { useSession } from "../auth/session-context";
import { useTenant } from "../tenant/tenant-context";

export function Shell({ children }: { children: ReactNode }) {
  const tenant = useTenant();
  const { user, logout } = useSession();
  const name = tenant.status === "tenant" ? tenant.tenant.name : "Agendamento";
  const staff = user?.role === "professional" || user?.role === "owner";

  return (
    <div className="shell">
      <header className="shell__header">
        <Link to="/" className="shell__brand">
          {name}
        </Link>
        <nav className="shell__nav" aria-label="Principal">
          {staff && <NavLink to="/painel">Painel</NavLink>}
          {user && (
            <button type="button" className="button button--ghost" onClick={() => void logout()}>
              Sair
            </button>
          )}
        </nav>
      </header>
      <main className="shell__main">{children}</main>
    </div>
  );
}
