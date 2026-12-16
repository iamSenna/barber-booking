import { useCallback, useState } from "react";
import { Link } from "react-router";

import { api, ensureCsrfCookie } from "../api/client";
import type { components } from "../api/schema";
import { PhoneAccess } from "../auth/PhoneAccess";
import { useSession } from "../auth/session-context";
import { ApiFailure, call, messageOf, type Slot } from "../booking/api";
import { formatLongDate, formatTime } from "../booking/format";
import { SlotPicker } from "../booking/SlotPicker";
import { useLoader } from "../booking/useLoader";
import { SessionGate } from "../components/SessionGate";
import { useTenant } from "../tenant/tenant-context";

type Booking = components["schemas"]["CustomerBooking"];
type Group = "upcoming" | "history";
type Action = "cancel" | "reschedule" | "send-link";
const labels = {
  confirmed: "Confirmado", cancelled: "Cancelado", no_show: "Não compareceu",
  done: "Atendido", pending_payment: "Aguardando sinal",
};

function Reminders() {
  const { state, replace, retry } = useLoader(useCallback(
    () => call(() => api.GET("/api/v1/me/reminders")), [],
  ));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function change(enabled: boolean) {
    if (state.status !== "ready") return;
    replace({ ...state.data, enabled });
    setBusy(true);
    setError("");
    try {
      await ensureCsrfCookie();
      replace(await call(() => api.POST("/api/v1/me/reminders", { body: { enabled } })));
    } catch (e) {
      setError(messageOf(e));
      retry();
    } finally {
      setBusy(false);
    }
  }
  if (state.status === "error") return <button className="button button--ghost" onClick={retry}>Recarregar preferências</button>;
  if (state.status !== "ready" || (!state.data.available && !state.data.enabled)) return null;
  return (
    <section className="card">
      <label className="reminder-choice">
        <input type="checkbox" checked={state.data.enabled} disabled={busy}
          onChange={(e) => void change(e.target.checked)} />
        <strong>Receber lembretes pelo WhatsApp</strong>
      </label>
      <p className="muted">Um aviso 2 horas antes da reserva, se o envio cair entre 8h e 20h no horário da barbearia. Desmarque para parar.</p>
      {busy && <small role="status">Salvando preferência…</small>}
      {error && <p className="alert" role="alert">{error}</p>}
    </section>
  );
}

function Reservation({ item, group, reload }: { item: Booking; group: Group; reload: (s: string) => void }) {
  const tenant = useTenant();
  const { refresh } = useSession();
  const [action, setAction] = useState<Action | null>(null);
  const [slot, setSlot] = useState<Slot | null>(null);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const zone = item.timezone;
  const history = group === "history";

  function open(next: Action | null) {
    setAction(next);
    setSlot(null);
    setKey(crypto.randomUUID());
    setError("");
  }

  async function confirm() {
    if (!action || busy) return;
    const params = { path: { id: item.id }, header: { "Idempotency-Key": key } };
    setBusy(true);
    setError("");
    try {
      await ensureCsrfCookie();
      if (action === "send-link") {
        const result = await call(() => api.POST("/api/v1/bookings/me/{id}/send-link", { params }));
        if (["failed", "expired", "revoked"].includes(result.state ?? "")) {
          setError("O link não foi enviado. Você pode fazer um novo pedido.");
        } else if (!result.state || result.state === "unknown") {
          setNotice("Envio sem confirmação. Confira seu WhatsApp e fale com a barbearia antes de repetir.");
        } else {
          setNotice(result.state === "delivered" ? "Link entregue." : "Pedido de envio registrado. Confira seu WhatsApp.");
        }
        setAction(null);
      } else if (action === "cancel") {
        await call(() => api.POST("/api/v1/bookings/me/{id}/cancel", { params }));
        reload("Horário cancelado.");
      } else if (slot) {
        await call(() => api.POST("/api/v1/bookings/me/{id}/reschedule", { params, body: { start: slot.start } }));
        reload("Horário remarcado.");
      }
    } catch (failure) {
      if (failure instanceof ApiFailure && failure.status === 403) await refresh();
      if (failure instanceof ApiFailure && failure.code === "network" && action !== "send-link") {
        reload("Sem confirmação da resposta. Confira o horário atualizado antes de repetir.");
      } else setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card reservation">
      <span className="muted">
        {history && item.status === "confirmed" ? "Horário passado" : labels[item.status]}
        {item.rescheduled && (item.status === "cancelled" ? " após remarcação" : " · Remarcado")}
      </span>
      <h2>{formatLongDate(item.start, zone)} às {formatTime(item.start, zone)}</h2>
      <p>{item.service_label} · {item.professional_label}</p>
      {notice && <p className="notice" role="status">{notice}</p>}
      {error && <p className="alert" role="alert">{error}</p>}
      {!history && !action && (
        <div className="actions">
          <button className="button" onClick={() => open("reschedule")}>Remarcar</button>
          <button className="button button--ghost" onClick={() => open("cancel")}>Cancelar horário</button>
          {!notice && <button className="button button--ghost" onClick={() => open("send-link")}>Receber link pelo WhatsApp</button>}
        </div>
      )}
      {action && (
        <div className="confirm">
          {action === "reschedule" && tenant.status === "tenant" && (
            <>
              <SlotPicker service={item.service} professional={item.professional} timeZone={zone}
                horizonDays={tenant.tenant.booking_horizon_days} value={slot}
                onChange={(s) => { setSlot(s); setKey(crypto.randomUUID()); }}
                onDayChange={() => setSlot(null)} />
              {slot && <p>Novo horário em {formatLongDate(slot.start, zone)} às {formatTime(slot.start, zone)}</p>}
            </>
          )}
          {action === "cancel" && <p>Cancelar este horário e liberar a vaga?</p>}
          {action === "send-link" && <p>Enviar o link “Meu horário” para o WhatsApp verificado?</p>}
          <div className="actions">
            <button className={action === "cancel" ? "button button--danger" : "button"}
              disabled={busy || (action === "reschedule" && !slot)} onClick={() => void confirm()}>
              {busy ? "Aguarde…" : action === "cancel" ? "Sim, cancelar" : action === "send-link" ? "Enviar link" : "Confirmar remarcação"}
            </button>
            <button className="button button--ghost" disabled={busy} onClick={() => open(null)}>Voltar</button>
          </div>
        </div>
      )}
    </article>
  );
}

function Schedule() {
  const [group, setGroup] = useState<Group>("upcoming");
  const [page, setPage] = useState(1);
  const [notice, setNotice] = useState("");
  const load = useCallback(() => call(() => api.GET("/api/v1/bookings/me", {
    params: { query: { group, page } },
  })), [group, page]);
  const { state, retry } = useLoader(load);
  function reload(message: string) {
    setNotice(message);
    setPage(1);
    retry();
  }
  return (
    <div className="customer-area">
      <nav className="tabs" aria-label="Minhas reservas">
        {(["upcoming", "history"] as const).map((value) => (
          <button key={value} className={value === group ? "tabs__on" : ""}
            aria-pressed={value === group} onClick={() => { setPage(1); setGroup(value); setNotice(""); }}>
            {value === "upcoming" ? "Próximos" : "Histórico"}
          </button>
        ))}
      </nav>
      {notice && <p className="notice" role="status">{notice}</p>}
      {state.status === "loading" && <p>Buscando horários…</p>}
      {state.status === "error" && <div role="alert"><p>{state.message}</p>
        <button className="button" onClick={retry}>Tentar de novo</button></div>}
      {state.status === "ready" && (
        <>
          {state.data.results.length === 0 && <p>{group === "upcoming" ? "Você ainda não tem horários marcados." : "Seu histórico está vazio."}</p>}
          {state.data.results.map((item) => <Reservation key={item.id} item={item} group={group} reload={reload} />)}
          {(state.data.previous || state.data.next) && <div className="actions">
            {state.data.previous && <button className="button button--ghost" onClick={() => setPage(page - 1)}>Anterior</button>}
            {state.data.next && <button className="button button--ghost" onClick={() => setPage(page + 1)}>Próxima página</button>}
          </div>}
        </>
      )}
      <Link to="/">Marcar outro horário</Link>
      <Reminders />
    </div>
  );
}

export function CustomerPage() {
  return (
    <SessionGate>
      {(user) => <>
        <h1>Meus horários</h1>
        {!user ? <section className="card"><PhoneAccess /></section>
          : user.role === "client" ? <Schedule key={user.id} />
          : <p>Saia da conta da equipe para acessar seus horários como cliente.</p>}
      </>}
    </SessionGate>
  );
}
