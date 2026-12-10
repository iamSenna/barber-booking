import { useCallback, useState, type FormEvent } from "react";

import { ApiFailure, fieldErrors, messageOf, type Professional } from "../booking/api";
import { useLoader } from "../booking/useLoader";
import { addDays, startOfDay } from "./dates";
import { createException, listBookings } from "./api";
import { Field } from "./Field";

interface Props {
  isOwner: boolean;
  professionals: Professional[];
  /** O profissional da conta logada (fixo para quem não é dono). */
  ownProfessional: number | undefined;
  defaultDay: string;
  timeZone: string;
  onClose: () => void;
  /** Salvou: o pai recarrega a agenda. */
  onSaved: () => void;
  onSessionLost: () => void;
}

/** Folha "Bloquear": fecha um dia ou põe uma janela especial no lugar da semana padrão. */
export function BlockForm(props: Props) {
  const { isOwner, professionals, timeZone } = props;
  const [professional, setProfessional] = useState<number | undefined>(
    isOwner ? professionals[0]?.id : props.ownProfessional,
  );
  const [date, setDate] = useState(props.defaultDay);
  const [whole, setWhole] = useState(true);
  const [start, setStart] = useState("09:00");
  const [end, setEnd] = useState("12:00");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});

  // Quantas reservas ativas já existem nesse dia (o bloqueio não as cancela). Enquanto não
  // souber, o envio espera; se a consulta falhar, o aviso diz que não conferiu.
  const countActive = useCallback(async () => {
    if (!professional || !date) return 0;
    const list = await listBookings({
      from: startOfDay(date, timeZone),
      to: startOfDay(addDays(date, 1), timeZone),
      professional,
    });
    return list.filter((b) => b.status === "confirmed" || b.status === "pending_payment").length;
  }, [professional, date, timeZone]);
  const { state: active, retry: recount } = useLoader(countActive);
  const existing = active.status === "ready" ? active.data : 0;
  const counting = active.status === "loading";

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!professional) {
      setError("Escolha o profissional.");
      return;
    }
    setBusy(true);
    setError(null);
    setFields({});
    try {
      await createException({
        professional,
        date,
        start: whole ? null : start,
        end: whole ? null : end,
        note: note.trim(),
      });
      props.onSaved();
      props.onClose();
    } catch (err) {
      if (err instanceof ApiFailure && err.status === 403) props.onSessionLost();
      const found = fieldErrors(err);
      setFields(found);
      const general = found.non_field_errors ?? found.detail;
      setError(Object.keys(found).length > 0 && !general ? null : (general ?? messageOf(err)));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="Bloquear horário">
      <form className="modal__sheet card form" onSubmit={(e) => void onSubmit(e)}>
        <h2>Bloquear horário</h2>
        {isOwner && (
          <Field label="Profissional" error={fields.professional}>
            <select
              value={professional ?? ""}
              onChange={(e) => setProfessional(e.target.value ? Number(e.target.value) : undefined)}
              required
            >
              {professionals.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="Dia" error={fields.date}>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
        </Field>
        <div className="segmented" role="group" aria-label="Tipo de bloqueio">
          <button
            type="button"
            className={whole ? "segmented__on" : ""}
            aria-pressed={whole}
            onClick={() => setWhole(true)}
          >
            Fechar o dia inteiro
          </button>
          <button
            type="button"
            className={whole ? "" : "segmented__on"}
            aria-pressed={!whole}
            onClick={() => setWhole(false)}
          >
            Janela especial
          </button>
        </div>
        {!whole && (
          <>
            <p className="muted">
              Nesse dia o profissional atende só neste horário, no lugar da semana padrão.
            </p>
            <div className="row">
              <Field label="Das" error={fields.start}>
                <input type="time" step={300} value={start} onChange={(e) => setStart(e.target.value)} required />
              </Field>
              <Field label="Às" error={fields.end}>
                <input type="time" step={300} value={end} onChange={(e) => setEnd(e.target.value)} required />
              </Field>
            </div>
          </>
        )}
        <Field label="Motivo (opcional)" error={fields.note}>
          <input type="text" value={note} maxLength={120} onChange={(e) => setNote(e.target.value)} />
        </Field>
        {existing > 0 && (
          <p className="notice" role="status">
            Há {existing} {existing === 1 ? "reserva" : "reservas"} neste dia; bloquear não{" "}
            {existing === 1 ? "a cancela" : "as cancela"}.
          </p>
        )}
        {active.status === "error" && (
          <p className="notice" role="status">
            Não deu para conferir as reservas deste dia; se houver alguma, bloquear não a
            cancela.{" "}
            <button type="button" className="button button--ghost" onClick={recount}>
              Conferir de novo
            </button>
          </p>
        )}
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="submit" className="button" disabled={busy || counting}>
            {busy ? "Salvando…" : counting ? "Conferindo reservas…" : "Bloquear"}
          </button>
          <button type="button" className="button button--ghost" onClick={props.onClose}>
            Cancelar
          </button>
        </div>
      </form>
    </div>
  );
}
