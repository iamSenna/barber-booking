import { useCallback, useMemo, useState } from "react";

import { useSession } from "../auth/session-context";
import { ApiFailure, messageOf, type Booking } from "../booking/api";
import { dayKey, formatTime } from "../booking/format";
import { useCatalog } from "../booking/useCatalog";
import { useLoader } from "../booking/useLoader";
import { useTenant } from "../tenant/tenant-context";
import { deleteException, listBookings, listExceptions, type AvailabilityException } from "./api";
import { BlockForm } from "./BlockForm";
import { BookingDetail } from "./BookingDetail";
import { STATUS_LABEL } from "./status";
import { addDays, labelOf, startOfDay, weekStart } from "./dates";
import { hhmm, ownProfessionalId } from "./labels";

type View = "day" | "week";

/** Agenda da equipe: dia ou semana, no fuso da barbearia. A API já devolve só o que a
 *  pessoa pode ver (profissional: a própria agenda; dono: todas). */
export function Agenda({ isOwner, userId }: { isOwner: boolean; userId: number }) {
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
  const [blocking, setBlocking] = useState(false);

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
      const [bookings, exceptions] = await Promise.all([
        listBookings({
          from: startOfDay(first, timeZone),
          to: startOfDay(addDays(first, span), timeZone),
          professional,
        }),
        listExceptions({ from: first, to: addDays(first, span - 1), professional }),
      ]);
      return { bookings, exceptions };
    } catch (e) {
      // 403: a sessão caiu; relê e o painel volta para o login.
      if (e instanceof ApiFailure && e.status === 403) void refresh();
      throw e;
    }
  }, [first, span, timeZone, professional, refresh]);
  const { state, retry } = useLoader(load);
  const open =
    state.status === "ready" && openId !== null
      ? (state.data.bookings.find((b) => b.id === openId) ?? null)
      : null;

  const professionals = catalog.state.status === "ready" ? catalog.state.data.professionals : [];
  const services = catalog.state.status === "ready" ? catalog.state.data.services : [];
  const nameOfProfessional = (id: number) =>
    professionals.find((p) => p.id === id)?.display_name ?? `Profissional ${id}`;
  const nameOfService = (id: number) => services.find((s) => s.id === id)?.name ?? `Serviço ${id}`;
  const showProfessional = isOwner && professionals.length > 1;

  const byDay = new Map<string, Booking[]>(days.map((d) => [d, []]));
  if (state.status === "ready") {
    const shown = state.data.bookings.filter((b) => showCancelled || b.status !== "cancelled");
    for (const b of shown.sort((a, c) => Date.parse(a.start) - Date.parse(c.start))) {
      byDay.get(dayKey(new Date(b.start), timeZone))?.push(b);
    }
  }

  const exceptionsByDay = new Map<string, AvailabilityException[]>(days.map((d) => [d, []]));
  if (state.status === "ready") {
    for (const x of state.data.exceptions) exceptionsByDay.get(x.date)?.push(x);
  }
  const ownId = ownProfessionalId(professionals, userId);
  // Quem tem agenda para bloquear: o dono, qualquer ativo; os demais, só a própria.
  const blockable = isOwner ? professionals.filter((p) => p.is_active !== false) : [];
  const canBlock = isOwner ? blockable.length > 0 : ownId !== undefined;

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
        {canBlock && catalog.state.status === "ready" && (
          <button type="button" className="button button--ghost" onClick={() => setBlocking(true)}>
            Bloquear
          </button>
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
          const closures = exceptionsByDay.get(d) ?? [];
          return (
            <section key={d} className="agenda__day">
              <h2>{labelOf(d)}</h2>
              {closures.length > 0 && (
                <ul className="agenda__list agenda__closures">
                  {closures.map((x) => (
                    <ClosureRow
                      key={x.id}
                      exception={x}
                      who={showProfessional ? nameOfProfessional(x.professional) : undefined}
                      onChanged={retry}
                      onSessionLost={() => void refresh()}
                    />
                  ))}
                </ul>
              )}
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
                          {view === "day" && b.customer.name && <small className="muted"> {b.customer.phone}</small>}
                          {b.source === "whatsapp" && <small className="muted"> via WhatsApp</small>}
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

      {blocking && (
        <BlockForm
          isOwner={isOwner}
          professionals={blockable}
          ownProfessional={ownId}
          defaultDay={day}
          timeZone={timeZone}
          onClose={() => setBlocking(false)}
          onSaved={retry}
          onSessionLost={() => void refresh()}
        />
      )}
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

/** "Fechado" ou "Atende das HH:MM às HH:MM (especial)" no cabeçalho do dia, com "Remover". */
function ClosureRow(props: {
  exception: AvailabilityException;
  who: string | undefined;
  onChanged: () => void;
  onSessionLost: () => void;
}) {
  const { exception: x } = props;
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onRemove() {
    if (!confirming) {
      setConfirming(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await deleteException(x.id);
      props.onChanged();
    } catch (e) {
      setConfirming(false);
      if (e instanceof ApiFailure && e.status === 403) props.onSessionLost();
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  }

  const text =
    x.start && x.end ? `Atende das ${hhmm(x.start)} às ${hhmm(x.end)} (especial)` : "Fechado";
  return (
    <li className="closure">
      <span className="closure__text">
        <strong>{text}</strong>
        {props.who && <small> · {props.who}</small>}
        {x.note && <small className="muted"> · {x.note}</small>}
      </span>
      <button type="button" className="button button--ghost" disabled={busy} onClick={() => void onRemove()}>
        {confirming ? "Confirmar a remoção" : "Remover"}
      </button>
      {error && (
        <p className="alert closure__error" role="alert">
          {error}
        </p>
      )}
    </li>
  );
}
