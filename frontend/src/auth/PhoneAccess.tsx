import { useEffect, useState, type FormEvent } from "react";
import { api, ensureCsrfCookie } from "../api/client";
import { call, messageOf } from "../booking/api";
import { normalizePhone } from "./phone";
import { useSession } from "./session-context";

export function PhoneAccess({ booking = false }: { booking?: boolean }) {
  const { refresh } = useSession();
  const [phone, setPhone] = useState("");
  const [name, setName] = useState("");
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (seconds <= 0) return;
    const timer = window.setTimeout(() => setSeconds(seconds - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [seconds]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const purpose = booking ? "first_booking" : "customer_login";
  const normalized = normalizePhone(phone);

  async function submit(event: FormEvent, resend = false) {
    event.preventDefault();
    if (busy) return;
    if (!/^\+[1-9]\d{7,14}$/.test(normalized) || (booking && !name.trim())) {
      setError(booking ? "Confira seu nome e WhatsApp com DDD." : "Informe o WhatsApp com DDD.");
      return;
    }
    setError("");
    setBusy(true);
    try {
      await ensureCsrfCookie();
      if (!challenge || resend) {
        const result = await call(() => api.POST("/api/v1/auth/code", {
          body: { phone: normalized, purpose },
        }));
        setChallenge(result.challenge);
        setSeconds(60);
        setCode("");
      } else {
        await call(() => api.POST("/api/v1/auth/code/verify", {
          body: { phone: normalized, purpose, code, challenge, name: name.trim() },
        }));
        await refresh();
      }
    } catch (e) {
      setError(messageOf(e));
      if (challenge && !resend) await refresh();
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="form" onSubmit={(e) => void submit(e)}>
      {challenge ? (
        <>
          <p role="status">
            {booking ? "Confira o WhatsApp" : "Se houver uma conta, o código chegará ao WhatsApp"} {normalized}.
            O código vence em 5 minutos.
          </p>
          <label className="field">
            <span>Código de 6 dígitos</span>
            <input disabled={busy} type="text" inputMode="numeric" autoComplete="one-time-code"
              value={code} required pattern="[0-9]{6}" maxLength={6}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
          </label>
        </>
      ) : (
        <>
          {booking && <label className="field">
            <span>Seu nome</span>
            <input disabled={busy} autoComplete="name" value={name} maxLength={120}
              onChange={(e) => setName(e.target.value)} required />
          </label>}
          <label className="field">
            <span>WhatsApp</span>
            <input disabled={busy} type="tel" autoComplete="tel" placeholder="(11) 99999-0000" value={phone}
              onChange={(e) => setPhone(e.target.value)} required />
          </label>
          <p className="muted">
            Ao pedir o código, você autoriza esta mensagem de acesso pelo WhatsApp.
            {booking && " Você ainda vai confirmar o agendamento."}
          </p>
        </>
      )}
      {error && <p role="alert" className="alert">{error}</p>}
      <button className="button" disabled={busy}>
        {busy ? "Aguarde…" : challenge ? "Verificar código" : "Receber código"}
      </button>
      {challenge && (
        <>
          <button type="button" className="button button--ghost" disabled={busy || seconds > 0}
            onClick={(e) => void submit(e, true)}>
            {seconds > 0 ? "Reenviar em " + seconds + " s" : "Reenviar código"}
          </button>
          <button type="button" className="button button--ghost" disabled={busy}
            onClick={() => { setChallenge(""); setCode(""); setError(""); }}>Trocar número</button>
        </>
      )}
    </form>
  );
}
