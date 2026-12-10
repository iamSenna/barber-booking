import { useState, type FormEvent } from "react";

import { useSession } from "../auth/session-context";
import { ApiFailure, fieldErrors, messageOf, type Professional, type Service } from "../booking/api";
import { formatDuration, formatPrice } from "../booking/format";
import { useCatalog } from "../booking/useCatalog";
import {
  createProfessional,
  createService,
  updateProfessional,
  updateService,
} from "./api";
import { Field } from "./Field";

/** Preço digitado ("35,50" ou "35.5") como decimal com ponto; `null` se não for um valor. */
function toDecimal(text: string): string | null {
  const t = text.trim().replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
  return Number(t).toFixed(2);
}

/** Catálogo da barbearia (só dono): serviços e profissionais; sem apagar, só desativar. */
export function Catalogo() {
  const { refresh } = useSession();
  const catalog = useCatalog();
  const [service, setService] = useState<Service | "new" | null>(null);
  const [professional, setProfessional] = useState<Professional | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (catalog.state.status === "loading") return <p className="muted">Carregando o catálogo…</p>;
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
  const { services, professionals } = catalog.state.data;
  const nameOf = (id: number) => professionals.find((p) => p.id === id)?.display_name ?? `#${id}`;

  async function toggle(run: () => Promise<unknown>) {
    setError(null);
    try {
      await run();
      catalog.retry();
    } catch (e) {
      if (e instanceof ApiFailure && e.status === 403) void refresh();
      setError(messageOf(e));
    }
  }

  return (
    <section className="agenda">
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}

      <div className="catalog__head">
        <h2>Serviços</h2>
        <button type="button" className="button" onClick={() => setService("new")}>
          Novo serviço
        </button>
      </div>
      <ul className="agenda__list">
        {services.map((s) => (
          <li key={s.id} className={`closure${s.is_active === false ? " closure--off" : ""}`}>
            <span className="closure__text">
              <strong>{s.name}</strong>
              {s.is_active === false && <small> · desativado</small>}
              <br />
              <small className="muted">
                {formatDuration(s.duration_minutes)} · {formatPrice(s.price)} ·{" "}
                {s.is_restricted
                  ? (s.professional_ids ?? []).map(nameOf).join(", ") || "ninguém"
                  : "todos os profissionais"}
              </small>
            </span>
            <div className="row row--buttons">
              <button type="button" className="button button--ghost" onClick={() => setService(s)}>
                Editar
              </button>
              <button
                type="button"
                className="button button--ghost"
                onClick={() =>
                  void toggle(() => updateService(s.id, { is_active: s.is_active === false }))
                }
              >
                {s.is_active === false ? "Reativar" : "Desativar"}
              </button>
            </div>
          </li>
        ))}
      </ul>

      <div className="catalog__head">
        <h2>Profissionais</h2>
        <button type="button" className="button" onClick={() => setProfessional("new")}>
          Novo profissional
        </button>
      </div>
      <ul className="agenda__list">
        {professionals.map((p) => (
          <li key={p.id} className={`closure${p.is_active === false ? " closure--off" : ""}`}>
            <span className="closure__text">
              <strong>{p.display_name}</strong>
              {p.is_active === false && <small> · desativado</small>}
              <br />
              <small className="muted">{p.user ? "Com login no painel" : "Sem login no painel"}</small>
            </span>
            <div className="row row--buttons">
              <button type="button" className="button button--ghost" onClick={() => setProfessional(p)}>
                Editar
              </button>
              <button
                type="button"
                className="button button--ghost"
                onClick={() =>
                  void toggle(() => updateProfessional(p.id, { is_active: p.is_active === false }))
                }
              >
                {p.is_active === false ? "Reativar" : "Desativar"}
              </button>
            </div>
          </li>
        ))}
      </ul>

      {service && (
        <ServiceForm
          service={service === "new" ? null : service}
          professionals={professionals}
          onClose={() => setService(null)}
          onSaved={catalog.retry}
          onSessionLost={() => void refresh()}
        />
      )}
      {professional && (
        <ProfessionalForm
          professional={professional === "new" ? null : professional}
          onClose={() => setProfessional(null)}
          onSaved={catalog.retry}
          onSessionLost={() => void refresh()}
        />
      )}
    </section>
  );
}

interface FormProps {
  onClose: () => void;
  onSaved: () => void;
  onSessionLost: () => void;
}

/** Estado comum dos dois formulários: ocupado, erro geral e erros por campo. */
function useSubmit(props: FormProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});

  async function submit(run: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    setFields({});
    try {
      await run();
      props.onSaved();
      props.onClose();
    } catch (err) {
      if (err instanceof ApiFailure && err.status === 403) props.onSessionLost();
      const found = fieldErrors(err);
      setFields(found);
      setError(Object.keys(found).length ? (found.non_field_errors ?? null) : messageOf(err));
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, fields, setFields, submit };
}

function ServiceForm(props: FormProps & { service: Service | null; professionals: Professional[] }) {
  const current = props.service;
  const [name, setName] = useState(current?.name ?? "");
  const [duration, setDuration] = useState(String(current?.duration_minutes ?? 30));
  const [price, setPrice] = useState(current ? current.price.replace(".", ",") : "");
  const [active, setActive] = useState(current?.is_active !== false);
  const [ids, setIds] = useState<number[]>(current?.professional_ids ?? []);
  const { busy, error, fields, setFields, submit } = useSubmit(props);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    const decimal = toDecimal(price);
    if (decimal === null) {
      setFields({ price: "Use só números, por exemplo 35,50." });
      return;
    }
    const body = {
      name: name.trim(),
      duration_minutes: Number(duration),
      price: decimal,
      is_active: active,
      professional_ids: ids,
    };
    void submit(() => (current ? updateService(current.id, body) : createService(body)));
  }

  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="Serviço">
      <form className="modal__sheet card form" onSubmit={onSubmit}>
        <h2>{current ? "Editar serviço" : "Novo serviço"}</h2>
        <Field label="Nome" error={fields.name}>
          <input type="text" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} required />
        </Field>
        <div className="row">
          <Field label="Duração (minutos)" error={fields.duration_minutes}>
            <input
              type="number"
              inputMode="numeric"
              min={5}
              step={5}
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
              required
            />
          </Field>
          <Field label="Preço (R$)" error={fields.price}>
            <input
              type="text"
              inputMode="decimal"
              placeholder="35,00"
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              required
            />
          </Field>
        </div>
        <fieldset className="checks">
          <legend>Quem atende (nenhum marcado: todos)</legend>
          {props.professionals.map((p) => (
            <label key={p.id} className="check">
              <input
                type="checkbox"
                checked={ids.includes(p.id)}
                onChange={(e) =>
                  setIds(e.target.checked ? [...ids, p.id] : ids.filter((id) => id !== p.id))
                }
              />
              <span>
                {p.display_name}
                {p.is_active === false ? " (desativado)" : ""}
              </span>
            </label>
          ))}
          {fields.professional_ids && <small className="field__error">{fields.professional_ids}</small>}
        </fieldset>
        <label className="check">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          <span>Ativo (aparece para os clientes)</span>
        </label>
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="submit" className="button" disabled={busy}>
            {busy ? "Salvando…" : "Salvar"}
          </button>
          <button type="button" className="button button--ghost" onClick={props.onClose}>
            Cancelar
          </button>
        </div>
      </form>
    </div>
  );
}

function ProfessionalForm(props: FormProps & { professional: Professional | null }) {
  const current = props.professional;
  const [name, setName] = useState(current?.display_name ?? "");
  const [active, setActive] = useState(current?.is_active !== false);
  const { busy, error, fields, submit } = useSubmit(props);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    const body = { display_name: name.trim(), is_active: active };
    void submit(() =>
      current ? updateProfessional(current.id, body) : createProfessional(body),
    );
  }

  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="Profissional">
      <form className="modal__sheet card form" onSubmit={onSubmit}>
        <h2>{current ? "Editar profissional" : "Novo profissional"}</h2>
        <Field label="Nome de exibição" error={fields.display_name}>
          <input type="text" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} required />
        </Field>
        {current && (
          <p className="muted">
            Login no painel: {current.user ? `conta nº ${current.user}` : "nenhum"}. A ligação com a
            conta é feita fora desta tela.
          </p>
        )}
        <label className="check">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          <span>Ativo (aparece para os clientes)</span>
        </label>
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="submit" className="button" disabled={busy}>
            {busy ? "Salvando…" : "Salvar"}
          </button>
          <button type="button" className="button button--ghost" onClick={props.onClose}>
            Cancelar
          </button>
        </div>
      </form>
    </div>
  );
}
