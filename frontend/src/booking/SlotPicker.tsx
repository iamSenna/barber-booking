import { useCallback, useState } from "react";

import { loadSlots, type Slot } from "./api";
import { formatTime, periodOf, upcomingDays, type Period } from "./format";
import { useLoader } from "./useLoader";

const FIRST_DAYS = 14;
const MORE_DAYS = 7;
const PERIODS: Period[] = ["Manhã", "Tarde", "Noite"];

interface Props {
  service: number;
  /** Sem profissional, a API junta todos os que atendem o serviço. */
  professional?: number;
  timeZone: string;
  /** `Tenant.booking_horizon_days` (de `GET /tenant`): além dele a API não oferece horário,
   *  então a tira de dias para aí. */
  horizonDays: number;
  value: Slot | null;
  onChange: (slot: Slot) => void;
}

/** Dia e horário (passo "Horário" do fluxo e o "Remarcar" de Meu horário): tira de até 14
 *  dias a partir de hoje, "mais dias" até o horizonte da barbearia e, no dia escolhido, os
 *  horários de `GET /slots` por período. */
export function SlotPicker({
  service,
  professional,
  timeZone,
  horizonDays,
  value,
  onChange,
}: Props) {
  const maxDays = Math.max(1, Math.floor(horizonDays));
  const [count, setCount] = useState(Math.min(FIRST_DAYS, maxDays));
  const days = upcomingDays(Math.min(count, maxDays), timeZone);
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
        {count < maxDays && (
          <button
            type="button"
            className="day day--more"
            onClick={() => setCount(Math.min(maxDays, count + MORE_DAYS))}
          >
            <small>mais</small>
            <strong>+{Math.min(MORE_DAYS, maxDays - count)}</strong>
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
