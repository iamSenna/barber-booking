import { useCallback, useState } from "react";

import { loadDays, loadSlots, type Slot } from "./api";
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
  onDayChange?: () => void;
}

/** Dia e horário (passo "Horário" do fluxo e o "Remarcar" de Meu horário): tira de até 14
 *  dias a partir de hoje, "mais dias" até o horizonte da barbearia e, no dia escolhido, os
 *  horários de `GET /slots` por período. Os dias sem atendimento (`GET /slots/days`) ficam
 *  desabilitados e o dia inicial é o primeiro com atendimento. */
export function SlotPicker({
  service,
  professional,
  timeZone,
  horizonDays,
  value,
  onChange,
  onDayChange,
}: Props) {
  const maxDays = Math.max(1, Math.floor(horizonDays) + 1);
  const [count, setCount] = useState(Math.min(FIRST_DAYS, maxDays));
  const [picked, setPicked] = useState<string | null>(null);
  const loadOpen = useCallback(() => loadDays(service, professional), [service, professional]);
  const { state: openState } = useLoader(loadOpen);
  // Se `/slots/days` falhar, o seletor segue como antes: todos os dias habilitados.
  const open = openState.status === "ready" ? new Set(openState.data) : null;

  const allDays = upcomingDays(maxDays, timeZone);
  const firstOpen = open ? allDays.findIndex((d) => open.has(d.key)) : 0;
  const shown = Math.max(Math.min(count, maxDays), firstOpen + 1);
  const days = allDays.slice(0, shown);
  const isOpen = (key: string) => !open || open.has(key);
  const day = picked && isOpen(picked) ? picked : (allDays[Math.max(firstOpen, 0)]?.key ?? "");
  const settled = openState.status !== "loading";
  const noneOpen = open !== null && firstOpen < 0;

  return (
    <div className="picker">
      <div className="days" role="listbox" aria-label="Dia">
        {days.map((d) => {
          const closed = !isOpen(d.key);
          return (
            <button
              key={d.key}
              type="button"
              role="option"
              aria-selected={d.key === day}
              aria-disabled={closed}
              disabled={closed}
              className={`day${d.key === day ? " day--selected" : ""}${closed ? " day--closed" : ""}`}
              onClick={() => {
                if (d.key !== day) onDayChange?.();
                setPicked(d.key);
              }}
            >
              <small>{d.weekday}</small>
              <strong>{d.dayOfMonth}</strong>
              <small>{closed ? "fechado" : d.month}</small>
            </button>
          );
        })}
        {shown < maxDays && (
          <button
            type="button"
            className="day day--more"
            onClick={() => setCount(Math.min(maxDays, shown + MORE_DAYS))}
          >
            <small>mais</small>
            <strong>+{Math.min(MORE_DAYS, maxDays - shown)}</strong>
            <small>dias</small>
          </button>
        )}
      </div>

      {!settled && <p className="muted">Procurando horários…</p>}
      {openState.status === "error" && (
        <p className="muted" role="status">
          Não deu para conferir os dias fechados; um dia sem horários pode estar fechado.
        </p>
      )}
      {noneOpen && <p className="muted">Sem atendimento nos próximos dias.</p>}
      {settled && !noneOpen && (
        <Times
          service={service}
          professional={professional}
          day={day}
          timeZone={timeZone}
          value={value}
          onChange={onChange}
        />
      )}
    </div>
  );
}

interface TimesProps {
  service: number;
  professional?: number;
  day: string;
  timeZone: string;
  value: Slot | null;
  onChange: (slot: Slot) => void;
}

/** Os horários livres do dia escolhido (`GET /slots`), por período. */
function Times({ service, professional, day, timeZone, value, onChange }: TimesProps) {
  const load = useCallback(
    () => loadSlots(service, day, professional),
    [service, day, professional],
  );
  const { state, retry } = useLoader(load);

  return (
    <>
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
    </>
  );
}
