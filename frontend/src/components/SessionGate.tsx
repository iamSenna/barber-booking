import { useEffect, type ReactNode } from "react";

import { useSession } from "../auth/session-context";
import type { User } from "../api/client";

// Resolve os três estados da sessão antes de uma página decidir o que mostrar:
// carregando, erro ao ler (com "tentar de novo", nunca confundido com "sem sessão") e pronto.
export function SessionGate({ children }: { children: (user: User | null) => ReactNode }) {
  const { status, user, refresh } = useSession();

  useEffect(() => {
    if (status === "idle") void refresh();
  }, [status, refresh]);

  if (status === "idle" || status === "loading") return <p className="muted">Carregando…</p>;
  if (status === "error") {
    return (
      <section className="card">
        <h1>Indisponível agora</h1>
        <p>Não deu para conferir a sua sessão.</p>
        <button type="button" className="button" onClick={() => void refresh()}>
          Tentar de novo
        </button>
      </section>
    );
  }
  return <>{children(user)}</>;
}
