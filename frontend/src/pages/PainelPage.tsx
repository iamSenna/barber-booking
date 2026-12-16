import { useState } from "react";
import { useSearchParams } from "react-router";

import { useSession } from "../auth/session-context";
import { SessionGate } from "../components/SessionGate";
import { Agenda } from "../painel/Agenda";
import { Conversas } from "../painel/Conversas";
import { Catalogo } from "../painel/Catalogo";
import { Disponibilidade } from "../painel/Disponibilidade";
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

type Tab = "agenda" | "disponibilidade" | "catalogo" | "conversas";

/** Abas do painel; a escolhida fica em `?tab=` para o recarregar manter a tela. */
function Panel({ user }: { user: { id: number; role: "professional" | "owner" } }) {
  const [params, setParams] = useSearchParams();
  const isOwner = user.role === "owner";
  const tabs: { key: Tab; label: string }[] = [
    { key: "agenda", label: "Agenda" },
    { key: "disponibilidade", label: "Disponibilidade" },
    { key: "conversas", label: "Conversas" },
    ...(isOwner ? [{ key: "catalogo" as const, label: "Catálogo" }] : []),
  ];
  const asked = params.get("tab");
  const tab = tabs.find((t) => t.key === asked)?.key ?? "agenda";

  return (
    <>
      <nav className="tabs" aria-label="Seções do painel">
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            className={t.key === tab ? "tabs__on" : ""}
            aria-current={t.key === tab ? "page" : undefined}
            onClick={() => setParams(t.key === "agenda" ? {} : { tab: t.key }, { replace: true })}
          >
            {t.label}
          </button>
        ))}
      </nav>
      {tab === "agenda" && <Agenda isOwner={isOwner} userId={user.id} />}
      {tab === "disponibilidade" && <Disponibilidade isOwner={isOwner} userId={user.id} />}
      {tab === "conversas" && <Conversas userId={user.id} />}
      {tab === "catalogo" && isOwner && <Catalogo />}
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
            <Panel user={{ id: user.id, role: user.role }} />
          </>
        );
      }}
    </SessionGate>
  );
}
