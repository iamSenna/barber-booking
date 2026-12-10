import { useState } from "react";

import { useSession } from "../auth/session-context";
import { SessionGate } from "../components/SessionGate";
import { Agenda } from "../painel/Agenda";
import { LoginPage } from "./LoginPage";

const ROLE_LABEL = { client: "cliente", professional: "profissional", owner: "dono" } as const;

function Header({ name, role }: { name: string; role: keyof typeof ROLE_LABEL }) {
  const { logout } = useSession();
  const [leaving, setLeaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onLogout() {
    setLeaving(true);
    setError(null);
    const message = await logout();
    setLeaving(false);
    if (message) setError(message);
  }

  return (
    <>
      <header className="painel__header">
        <div>
          <h1>{name}</h1>
          <p className="muted">{ROLE_LABEL[role]}</p>
        </div>
        <button
          type="button"
          className="button button--ghost"
          disabled={leaving}
          onClick={() => void onLogout()}
        >
          {leaving ? "Saindo…" : "Sair"}
        </button>
      </header>
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

export function PainelPage() {
  return (
    <SessionGate>
      {(user) => {
        if (!user) return <LoginPage title="Painel do barbeiro" />;
        if (user.role === "client") {
          return (
            <section className="card">
              <h1>Área do barbeiro</h1>
              <p>Sua conta é de cliente. Peça ao dono da barbearia para mudar o seu papel.</p>
            </section>
          );
        }
        return (
          <>
            <Header name={user.name || user.phone} role={user.role} />
            <Agenda isOwner={user.role === "owner"} />
          </>
        );
      }}
    </SessionGate>
  );
}
