import { useState, type FormEvent } from "react";

import { useSession } from "../auth/session-context";

export function LoginPage({ title = "Entrar" }: { title?: string }) {
  const { login } = useSession();
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);
    const message = await login(phone, password);
    setPending(false);
    if (message) setError(message);
  }

  return (
    <section className="card">
      <h1>{title}</h1>
      <p className="muted">Use o telefone e a senha da sua conta nesta barbearia.</p>
      <form className="form" onSubmit={(event) => void onSubmit(event)} noValidate>
        <label className="field">
          <span>Telefone</span>
          <input
            type="tel"
            name="phone"
            inputMode="tel"
            autoComplete="tel"
            placeholder="(11) 99999-9999"
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            required
          />
        </label>
        <label className="field">
          <span>Senha</span>
          <input
            type="password"
            name="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="button" disabled={pending || !phone || !password}>
          {pending ? "Entrando…" : "Entrar"}
        </button>
      </form>
    </section>
  );
}
