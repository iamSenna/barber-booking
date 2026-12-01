import { SessionGate } from "../components/SessionGate";
import { useTenant } from "../tenant/tenant-context";
import { LoginPage } from "./LoginPage";

export function HomePage() {
  const tenant = useTenant();
  const barbearia = tenant.status === "tenant" ? tenant.tenant.name : "a barbearia";

  return (
    <SessionGate>
      {(user) =>
        user ? (
          <section className="card">
            <h1>Olá, {user.name || user.phone}</h1>
            <p>Você está em {barbearia}.</p>
            <p className="muted">
              O agendamento pelo link chega na v0.2: escolher serviço, barbeiro e horário.
            </p>
          </section>
        ) : (
          <LoginPage />
        )
      }
    </SessionGate>
  );
}
