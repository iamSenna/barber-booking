import { useCallback, useState, type FormEvent } from "react";

import { useSession } from "../auth/session-context";
import { ApiFailure, fieldErrors, messageOf } from "../booking/api";
import { useCatalog } from "../booking/useCatalog";
import { useLoader } from "../booking/useLoader";
import {
  createAvailability,
  deleteAvailability,
  listAvailabilities,
  updateAvailability,
  type Availability,
} from "./api";
import { Field } from "./Field";
import { hhmm, ownProfessionalId, WEEKDAYS } from "./labels";

/** Semana padrão: as janelas de atendimento por dia da semana. O dono escolhe o
 *  profissional; os demais veem só a própria agenda. */
export function Disponibilidade({ isOwner, userId }: { isOwner: boolean; userId: number }) {
  const catalog = useCatalog();
  if (catalog.state.status === "loading") return <p className="muted">Carregando…</p>;
  if (catalog.state.status === "error") {
    return (
      <div className="alert" role="alert">
        <p>{catalog.state.message}</p>
        <button type="button" className="button" onClick={catalog.retry}>
          Tentar de novo
        </button>
      </div>
    );
  }
  const professionals = catalog.state.data.professionals;
  const ownId = ownProfessionalId(professionals, userId);
  if (!isOwner && ownId === undefined) {
    return <p className="muted">Sua conta não está ligada a um profissional. Fale com o dono.</p>;
  }
  return <Weekly isOwner={isOwner} professionals={professionals} ownId={ownId} />;
}

function Weekly(props: {
  isOwner: boolean;
  professionals: { id: number; display_name: string; is_active?: boolean }[];
  ownId: number | undefined;
}) {
  const { refresh } = useSession();
  const [chosen, setChosen] = useState<number | undefined>(undefined);
  const professional = props.isOwner ? (chosen ?? props.professionals[0]?.id) : props.ownId;

  const load = useCallback(async () => {
    try {
      return await listAvailabilities(professional);
    } catch (e) {
      if (e instanceof ApiFailure && e.status === 403) void refresh();
      throw e;
    }
  }, [professional, refresh]);
  const { state, retry } = useLoader(load);

  if (professional === undefined) return <p className="muted">Cadastre um profissional primeiro.</p>;

  return (
    <section className="agenda">
      {props.isOwner && (
        <Field label="Profissional">
          <select
            value={professional}
            onChange={(e) => setChosen(Number(e.target.value))}
          >
            {props.professionals.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
                {p.is_active === false ? " (inativo)" : ""}
              </option>
            ))}
          </select>
        </Field>
      )}
      {state.status === "loading" && <p className="muted">Carregando as janelas…</p>}
      {state.status === "error" && (
        <div className="alert" role="alert">
          <p>{state.message}</p>
          <button type="button" className="button" onClick={retry}>
            Tentar de novo
          </button>
        </div>
      )}
      {state.status === "ready" && (
        <>
          {WEEKDAYS.map((label, weekday) => {
            const rows = state.data.filter((a) => a.weekday === weekday);
            return (
              <section key={weekday} className="agenda__day">
                <h2>{label}</h2>
                {rows.length === 0 ? (
                  <p className="muted">Fechado (sem janelas).</p>
                ) : (
                  <ul className="agenda__list">
                    {rows.map((a) => (
                      <WindowRow key={a.id} window={a} onChanged={retry} onSessionLost={() => void refresh()} />
                    ))}
                  </ul>
                )}
              </section>
            );
          })}
          <AddWindow professional={professional} onAdded={retry} onSessionLost={() => void refresh()} />
        </>
      )}
    </section>
  );
}

function WindowRow(props: { window: Availability; onChanged: () => void; onSessionLost: () => void }) {
  const a = props.window;
  const [editing, setEditing] = useState(false);
  const [start, setStart] = useState(hhmm(a.start));
  const [end, setEnd] = useState(hhmm(a.end));
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function fail(e: unknown) {
    if (e instanceof ApiFailure && e.status === 403) props.onSessionLost();
    const fields = fieldErrors(e);
    setError(fields.start ?? fields.end ?? fields.non_field_errors ?? messageOf(e));
  }

  async function onSave(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await updateAvailability(a.id, { start, end });
      setEditing(false);
      props.onChanged();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function onDelete() {
    if (!confirming) {
      setConfirming(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await deleteAvailability(a.id);
      props.onChanged();
    } catch (err) {
      setConfirming(false);
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="closure">
      {editing ? (
        <form className="form" onSubmit={(e) => void onSave(e)}>
          <div className="row">
            <Field label="Das">
              <input type="time" step={300} value={start} onChange={(e) => setStart(e.target.value)} required />
            </Field>
            <Field label="Às">
              <input type="time" step={300} value={end} onChange={(e) => setEnd(e.target.value)} required />
            </Field>
          </div>
          <div className="actions">
            <button type="submit" className="button" disabled={busy}>
              Salvar
            </button>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => {
                setEditing(false);
                setError(null);
                setStart(hhmm(a.start));
                setEnd(hhmm(a.end));
              }}
            >
              Cancelar
            </button>
          </div>
        </form>
      ) : (
        <>
          <strong className="closure__text">
            {hhmm(a.start)} às {hhmm(a.end)}
          </strong>
          <div className="row row--buttons">
            <button type="button" className="button button--ghost" disabled={busy} onClick={() => setEditing(true)}>
              Editar
            </button>
            <button type="button" className="button button--ghost" disabled={busy} onClick={() => void onDelete()}>
              {confirming ? "Confirmar" : "Apagar"}
            </button>
          </div>
        </>
      )}
      {error && (
        <p className="alert closure__error" role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

function AddWindow(props: { professional: number; onAdded: () => void; onSessionLost: () => void }) {
  const [weekday, setWeekday] = useState(0);
  const [start, setStart] = useState("09:00");
  const [end, setEnd] = useState("18:00");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setFields({});
    try {
      await createAvailability({ professional: props.professional, weekday: weekday as Availability["weekday"], start, end });
      props.onAdded();
    } catch (err) {
      if (err instanceof ApiFailure && err.status === 403) props.onSessionLost();
      const found = fieldErrors(err);
      setFields(found);
      setError(Object.keys(found).length ? (found.non_field_errors ?? null) : messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card form" onSubmit={(e) => void onSubmit(e)}>
      <h2>Adicionar janela</h2>
      <Field label="Dia da semana" error={fields.weekday}>
        <select value={weekday} onChange={(e) => setWeekday(Number(e.target.value))}>
          {WEEKDAYS.map((label, i) => (
            <option key={label} value={i}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      <div className="row">
        <Field label="Das" error={fields.start}>
          <input type="time" step={300} value={start} onChange={(e) => setStart(e.target.value)} required />
        </Field>
        <Field label="Às" error={fields.end}>
          <input type="time" step={300} value={end} onChange={(e) => setEnd(e.target.value)} required />
        </Field>
      </div>
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
      <button type="submit" className="button" disabled={busy}>
        {busy ? "Salvando…" : "Adicionar"}
      </button>
    </form>
  );
}
