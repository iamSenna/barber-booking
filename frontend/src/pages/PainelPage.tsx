import { SessionGate } from "../components/SessionGate";
import { LoginPage } from "./LoginPage";

const ROLE_LABEL = { client: "cliente", professional: "profissional", owner: "dono" } as const;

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
          <section className="card">
            <h1>Painel</h1>
            <p>
              {user.name || user.phone}, {ROLE_LABEL[user.role]}.
            </p>
            <p className="muted">
              Agenda do dia e da semana, cancelamentos e bloqueios chegam na v0.2.
            </p>
          </section>
        );
      }}
    </SessionGate>
  );
}
