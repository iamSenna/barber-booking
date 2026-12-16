import { useCallback, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiFailure,
  cancelBooking,
  getBooking,
  messageOf,
  rescheduleBooking,
  type PublicBooking as Booking,
  type Slot,
} from "../booking/api";
import { formatLongDate, formatTime } from "../booking/format";
import { SlotPicker } from "../booking/SlotPicker";
import { useCatalog } from "../booking/useCatalog";
import { useLoader } from "../booking/useLoader";
import { useTenant } from "../tenant/tenant-context";

const STATUS_LABEL: Record<Booking["status"], string> = {
  confirmed: "Confirmado",
  pending_payment: "Aguardando sinal",
  cancelled: "Cancelado",
  done: "Atendido",
  no_show: "Não compareceu",
};

type Mode = "view" | "cancel" | "reschedule";

/** Rota `/r/:token` (#17, ADR 0005): a reserva do link, com cancelar e remarcar. O token
 *  segue a remarcação no servidor, então depois de remarcar a mesma URL mostra a nova. */
export function MyBookingPage() {
  const { token = "" } = useParams();
  const tenant = useTenant();
  const load = useCallback(() => getBooking(token), [token]);
  const { state, retry, replace } = useLoader(load);

  if (tenant.status !== "tenant") return null;

  if (state.status === "loading") return <p className="muted">Carregando…</p>;
  if (state.status === "error") {
    // Token adulterado, de outra barbearia ou já vencido: a API responde `token_invalido`.
    const invalid = state.code === "token_invalido";
    return (
      <section className="card">
        <h1>{invalid ? "Link sem reserva" : "Indisponível agora"}</h1>
        <p>{state.message}</p>
        {invalid ? (
          <Link to="/" className="button">
            Fazer um agendamento
          </Link>
        ) : (
          <button type="button" className="button" onClick={retry}>
            Tentar de novo
          </button>
        )}
      </section>
    );
  }
  return (
    <Details
      token={token}
      booking={state.data}
      timeZone={tenant.tenant.timezone}
      horizonDays={tenant.tenant.booking_horizon_days}
      onChange={replace}
    />
  );
}

const UNSURE =
  "Sem resposta da barbearia. Confira abaixo se o horário mudou; se não, tente de novo.";

function Details({
  token,
  booking,
  timeZone,
  horizonDays,
  onChange,
}: {
  token: string;
  booking: Booking;
  timeZone: string;
  horizonDays: number;
  onChange: (booking: Booking) => void;
}) {
  const catalog = useCatalog();
  const [mode, setMode] = useState<Mode>("view");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [operationKey, setOperationKey] = useState("");
  const [slot, setSlot] = useState<Slot | null>(null);

  const active = booking.status === "confirmed" || booking.status === "pending_payment";
  const names = catalog.state.status === "ready" ? catalog.state.data : null;
  const service = names?.services.find((s) => s.id === booking.service);
  const professional = names?.professionals.find((p) => p.id === booking.professional);

  function open(next: Mode) {
    setNotice(null);
    setError(null);
    setSlot(null);
    setOperationKey(crypto.randomUUID());
    setMode(next);
  }

  /** Sem resposta (rede, timeout) o pedido pode ter sido feito mesmo assim: relê a reserva
   *  pelo token (que segue a remarcação) para a tela mostrar o que vale no servidor, em vez
   *  de deixar o cliente cancelar ou remarcar de novo às cegas. */
  async function afterFailure(failure: unknown) {
    if (
      failure instanceof ApiFailure &&
      ["network", "reserva_alterada", "reserva_nao_ativa"].includes(failure.code ?? "")
    ) {
      try {
        onChange(await getBooking(token));
        setMode("view");
        setSlot(null);
        setError(failure.code === "network" ? UNSURE : messageOf(failure));
        return;
      } catch {
        // Continua sem rede: fica a mensagem da falha original.
      }
    }
    setError(messageOf(failure));
  }

  async function cancel() {
    setPending(true);
    setError(null);
    try {
      onChange(await cancelBooking(token, booking.id, operationKey));
      setMode("view");
      setNotice("Horário cancelado. Ele ficou livre para outra pessoa.");
    } catch (failure) {
      await afterFailure(failure);
    } finally {
      setPending(false);
    }
  }

  async function reschedule() {
    if (!slot) return;
    setPending(true);
    setError(null);
    try {
      const created = await rescheduleBooking(token, slot.start, booking.id, operationKey);
      // A URL não muda: o link antigo já aponta para a reserva nova (decisão de 07/12).
      onChange(created);
      setMode("view");
      setSlot(null);
      setNotice(
        `Remarcado para ${formatLongDate(created.start, timeZone)} às ${formatTime(created.start, timeZone)}.`,
      );
    } catch (failure) {
      await afterFailure(failure);
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="card">
      <h1>Meu horário</h1>
      <p className={`status status--${booking.status}`}>{STATUS_LABEL[booking.status]}</p>
      <dl className="summary">
        <div>
          <dt>Quando</dt>
          <dd>
            {formatLongDate(booking.start, timeZone)} · {formatTime(booking.start, timeZone)}–
            {formatTime(booking.end, timeZone)}
          </dd>
        </div>
        <div>
          <dt>Serviço</dt>
          <dd>{service?.name ?? "Serviço"}</dd>
        </div>
        <div>
          <dt>Com</dt>
          <dd>{professional?.display_name ?? "Profissional da barbearia"}</dd>
        </div>
      </dl>

      {notice && <p className="notice">{notice}</p>}
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}

      {active && mode === "view" && (
        <div className="actions">
          <button type="button" className="button" onClick={() => open("reschedule")}>
            Remarcar
          </button>
          <button type="button" className="button button--ghost" onClick={() => open("cancel")}>
            Cancelar horário
          </button>
        </div>
      )}

      {active && mode === "cancel" && (
        <div className="confirm">
          <p>Cancelar este horário? Ele fica livre para outra pessoa na hora.</p>
          <div className="actions">
            <button
              type="button"
              className="button button--danger"
              disabled={pending}
              onClick={() => void cancel()}
            >
              {pending ? "Cancelando…" : "Sim, cancelar"}
            </button>
            <button
              type="button"
              className="button button--ghost"
              disabled={pending}
              onClick={() => open("view")}
            >
              Manter
            </button>
          </div>
        </div>
      )}

      {active && mode === "reschedule" && (
        <div className="confirm">
          <h2>Novo horário</h2>
          <SlotPicker
            service={booking.service}
            professional={booking.professional}
            timeZone={timeZone}
            horizonDays={horizonDays}
            value={slot}
            onChange={(next) => {
              if (slot?.start !== next.start) setOperationKey(crypto.randomUUID());
              setSlot(next);
            }}
            onDayChange={() => setSlot(null)}
          />
          <div className="actions">
            <button
              type="button"
              className="button"
              disabled={pending || !slot}
              onClick={() => void reschedule()}
            >
              {pending
                ? "Remarcando…"
                : slot
                  ? `Remarcar para ${formatLongDate(slot.start, timeZone)} às ${formatTime(slot.start, timeZone)}`
                  : "Escolha um horário"}
            </button>
            <button
              type="button"
              className="button button--ghost"
              disabled={pending}
              onClick={() => open("view")}
            >
              Voltar
            </button>
          </div>
        </div>
      )}

      {!active && (
        <Link to="/" className="button">
          Fazer um novo agendamento
        </Link>
      )}
    </section>
  );
}
