import { useCallback, useState } from "react";

import { loadSlots, type Slot } from "./api";
import { formatTime, periodOf, upcomingDays, type Period } from "./format";
import { useLoader } from "./useLoader";

const FIRST_DAYS = 14;
const MORE_DAYS = 7;
const MAX_DAYS = 30; // `Tenant.booking_horizon_days` padrão; além dele a API devolve vazio
const PERIODS: Period[] = ["Manhã", "Tarde", "Noite"];

interface Props {
  service: number;
  /** Sem profissional, a API junta todos os que atendem o serviço. */
  professional?: number;
  timeZone: string;
  value: Slot | null;
  onChange: (slot: Slot) => void;
}

/** Dia e horário (passo "Horário" do fluxo e o "Remarcar" de Meu horário): tira de 14 dias
 *  a partir de hoje e, no dia escolhido, os horários de `GET /slots` por período. */
export function SlotPicker({ service, professional, timeZone, value, onChange }: Props) {
  const [count, setCount] = useState(FIRST_DAYS);
  const days = upcomingDays(count, timeZone);
  const [day, setDay] = useState(days[0]?.key ?? "");
  const load = useCallback(
    () => loadSlots(service, day, professional),
    [service, day, professional],
  );
  const { state, retry } = useLoader(load);

  return (
    <div className="picker">
      <div className="days" role="listbox" aria-label="Dia">
        {days.map((d) => (
          <button
            key={d.key}
            type="button"
            role="option"
            aria-selected={d.key === day}
            className={`day${d.key === day ? " day--selected" : ""}`}
            onClick={() => setDay(d.key)}
          >
            <small>{d.weekday}</small>
            <strong>{d.dayOfMonth}</strong>
            <small>{d.month}</small>
          </button>
        ))}
        {count < MAX_DAYS && (
          <button
            type="button"
            className="day day--more"
            onClick={() => setCount(Math.min(MAX_DAYS, count + MORE_DAYS))}
          >
            <small>mais</small>
            <strong>+{MORE_DAYS}</strong>
            <small>dias</small>
          </button>
        )}
      </div>

      {state.status === "loading" && <p className="muted">Procurando horários…</p>}
      {state.status === "error" && (
        <div className="alert" role="alert">
          <p>{state.message}</p>
          <button type="button" className="button button--ghost" onClick={retry}>
            Tentar de novo
          </button>
        </div>
      )}
      {state.status === "ready" && state.data.length === 0 && (
        <p className="muted">Nenhum horário livre neste dia. Tente outro.</p>
      )}
      {state.status === "ready" &&
        PERIODS.map((period) => {
          const slots = state.data.filter((s) => periodOf(s.start, timeZone) === period);
          if (!slots.length) return null;
          return (
            <section key={period} className="period">
              <h3>{period}</h3>
              <div
                className="slots"
                role="listbox"
                aria-label={`Horários da ${period.toLowerCase()}`}
              >
                {slots.map((slot) => {
                  const selected =
                    value?.start === slot.start && value.professional === slot.professional;
                  return (
                    <button
                      key={`${slot.start}-${slot.professional}`}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className={`slot${selected ? " slot--selected" : ""}`}
                      onClick={() => onChange(slot)}
                    >
                      {formatTime(slot.start, timeZone)}
                    </button>
                  );
                })}
              </div>
            </section>
          );
        })}
    </div>
  );
}
