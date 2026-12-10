import { useCallback, useMemo, useState } from "react";

import { useSession } from "../auth/session-context";
import { ApiFailure, type Booking } from "../booking/api";
import { dayKey, formatTime } from "../booking/format";
import { useCatalog } from "../booking/useCatalog";
import { useLoader } from "../booking/useLoader";
import { useTenant } from "../tenant/tenant-context";
import { listBookings } from "./api";
import { BookingDetail } from "./BookingDetail";
import { STATUS_LABEL } from "./status";
import { addDays, labelOf, startOfDay, weekStart } from "./dates";

type View = "day" | "week";

/** Agenda da equipe: dia ou semana, no fuso da barbearia. A API já devolve só o que a
 *  pessoa pode ver (profissional: a própria agenda; dono: todas). */
export function Agenda({ isOwner }: { isOwner: boolean }) {
  const tenant = useTenant();
  const { refresh } = useSession();
  const catalog = useCatalog();
  const timeZone = tenant.status === "tenant" ? tenant.tenant.timezone : "UTC";
  const tenantName = tenant.status === "tenant" ? tenant.tenant.name : "";

  // "Hoje" recalcula na hora do clique: o painel pode ficar aberto virando a meia-noite.
  const todayKey = () => dayKey(new Date(), timeZone);
  const [view, setView] = useState<View>("day");
  const [day, setDay] = useState(todayKey);
  const [professional, setProfessional] = useState<number | undefined>(undefined);
  const [showCancelled, setShowCancelled] = useState(false);
  // Só o id: a ficha aberta mostra sempre a reserva como veio na última carga da agenda.
  const [openId, setOpenId] = useState<number | null>(null);

  const first = view === "week" ? weekStart(day) : day;
  const span = view === "week" ? 7 : 1;
  const days = useMemo(
    () => Array.from({ length: span }, (_, i) => addDays(first, i)),
    [first, span],
  );

  const load = useCallback(async () => {
    try {
      // Sem filtro de situação: a agenda mostra tudo que não é cancelado (não só
      // `confirmed`), e as canceladas ficam na mão para o "Mostrar canceladas" sem recarregar.
      return await listBookings({
        from: startOfDay(first, timeZone),
        to: startOfDay(addDays(first, span), timeZone),
        professional,
      });
    } catch (e) {
      // 403: a sessão caiu; relê e o painel volta para o login.
      if (e instanceof ApiFailure && e.status === 403) void refresh();
      throw e;
    }
  }, [first, span, timeZone, professional, refresh]);
  const { state, retry } = useLoader(load);
  const open =
    state.status === "ready" && openId !== null
      ? (state.data.find((b) => b.id === openId) ?? null)
      : null;

  const professionals = catalog.state.status === "ready" ? catalog.state.data.professionals : [];
  const services = catalog.state.status === "ready" ? catalog.state.data.services : [];
  const nameOfProfessional = (id: number) =>
    professionals.find((p) => p.id === id)?.display_name ?? `Profissional ${id}`;
  const nameOfService = (id: number) => services.find((s) => s.id === id)?.name ?? `Serviço ${id}`;
  const showProfessional = isOwner && professionals.length > 1;

  const byDay = new Map<string, Booking[]>(days.map((d) => [d, []]));
  if (state.status === "ready") {
    const shown = state.data.filter((b) => showCancelled || b.status !== "cancelled");
    for (const b of shown.sort((a, c) => Date.parse(a.start) - Date.parse(c.start))) {
      byDay.get(dayKey(new Date(b.start), timeZone))?.push(b);
    }
  }

  const step = span;
  return (
    <section className="agenda">
      <div className="agenda__toolbar">
        <div className="segmented" role="group" aria-label="Visão">
          <button
            type="button"
            className={view === "day" ? "segmented__on" : ""}
            aria-pressed={view === "day"}
            onClick={() => setView("day")}
          >
            Dia
          </button>
          <button
            type="button"
            className={view === "week" ? "segmented__on" : ""}
            aria-pressed={view === "week"}
            onClick={() => setView("week")}
          >
            Semana
          </button>
        </div>
        <div className="agenda__nav">
          <button type="button" className="button button--ghost" onClick={() => setDay(addDays(day, -step))}>
            {view === "day" ? "Ontem" : "Anterior"}
          </button>
          <button type="button" className="button button--ghost" onClick={() => setDay(todayKey())}>
            Hoje
          </button>
          <button type="button" className="button button--ghost" onClick={() => setDay(addDays(day, step))}>
            {view === "day" ? "Amanhã" : "Próxima"}
          </button>
        </div>
        <label className="field">
          <span>Dia</span>
          <input
            type="date"
            value={day}
            onChange={(e) => e.target.value && setDay(e.target.value)}
          />
        </label>
        {showProfessional && (
          <label className="field">
            <span>Profissional</span>
            <select
              value={professional ?? ""}
              onChange={(e) => setProfessional(e.target.value ? Number(e.target.value) : undefined)}
            >
              <option value="">Todos</option>
              {professionals.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={showCancelled}
            onChange={(e) => setShowCancelled(e.target.checked)}
          />
          <span>Mostrar canceladas</span>
        </label>
      </div>

      {catalog.state.status === "error" && (
        <div className="alert" role="alert">
          <p>Não deu para carregar os nomes de serviços e profissionais: {catalog.state.message}</p>
          <button type="button" className="button" onClick={catalog.retry}>
            Tentar de novo
          </button>
        </div>
      )}
      {state.status === "loading" && <p className="muted">Carregando a agenda…</p>}
      {state.status === "error" && (
        <div className="alert" role="alert">
          <p>{state.message}</p>
          <button type="button" className="button" onClick={retry}>
            Tentar de novo
          </button>
        </div>
      )}
      {state.status === "ready" &&
        days.map((d) => {
          const items = byDay.get(d) ?? [];
          return (
            <section key={d} className="agenda__day">
              <h2>{labelOf(d)}</h2>
              {items.length === 0 ? (
                <p className="muted">{view === "week" ? "sem reservas" : "Sem reservas neste dia."}</p>
              ) : (
                <ul className="agenda__list">
                  {items.map((b) => (
                    <li key={b.id}>
                      <button
                        type="button"
                        className={`entry ${view === "week" ? "entry--compact" : ""}`}
                        onClick={() => setOpenId(b.id)}
                      >
                        <strong className="entry__time">
                          {formatTime(b.start, timeZone)}
                          {view === "day" && <small> até {formatTime(b.end, timeZone)}</small>}
                        </strong>
                        <span className="entry__main">
                          {b.customer.name || b.customer.phone} · {nameOfService(b.service)}
                          {showProfessional && <small> · {nameOfProfessional(b.professional)}</small>}
                          {view === "day" && <small className="muted"> {b.customer.phone}</small>}
                        </span>
                        {(view === "day" || b.status !== "confirmed") && (
                          <span className={`status status--${b.status}`}>{STATUS_LABEL[b.status]}</span>
                        )}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          );
        })}

      {open && (
        <BookingDetail
          booking={open}
          serviceName={nameOfService(open.service)}
          professionalName={nameOfProfessional(open.professional)}
          timeZone={timeZone}
          tenantName={tenantName}
          onClose={() => setOpenId(null)}
          onChanged={retry}
          onSessionLost={() => void refresh()}
        />
      )}
    </section>
  );
}
