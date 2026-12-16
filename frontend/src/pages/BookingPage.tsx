import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";

import type { User } from "../api/client";
import { PhoneAccess } from "../auth/PhoneAccess";
import { useSession } from "../auth/session-context";
import { SessionGate } from "../components/SessionGate";
import { normalizePhone } from "../auth/phone";
import {
  createBooking,
  eligibleProfessionals,
  messageOf,
  type BookingResult,
  type Catalog,
  type Professional,
  type Service,
  type Slot,
} from "../booking/api";
import { formatDuration, formatLongDate, formatPrice, formatTime } from "../booking/format";
import { SlotPicker } from "../booking/SlotPicker";
import { Steps } from "../booking/Steps";
import { useCatalog } from "../booking/useCatalog";
import { useTenant } from "../tenant/tenant-context";

// A API só aceita E.164; `normalizePhone` já pôs o +55 em quem digitou só os dígitos.
const E164 = /^\+[1-9]\d{7,14}$/;
const ANY = "any";

type Step = "service" | "professional" | "time" | "details";

/** Rota `/` (#17): o cliente agenda no celular em menos de um minuto, sem conta nem senha
 *  (ADR 0005), e no fim recebe o link "Meu horário". */
export function BookingPage() {
  const tenant = useTenant();
  const catalog = useCatalog();

  if (tenant.status !== "tenant") return null;
  if (catalog.state.status === "loading") return <p className="muted">Carregando…</p>;
  if (catalog.state.status === "error") {
    return (
      <section className="card">
        <h1>Indisponível agora</h1>
        <p>{catalog.state.message}</p>
        <button type="button" className="button" onClick={catalog.retry}>
          Tentar de novo
        </button>
      </section>
    );
  }
  const { data } = catalog.state;
  return (
    <SessionGate>
      {(user) => {
        const staff = user?.role === "professional" || user?.role === "owner";
        const professionals = data.professionals.filter(
          (p) => p.is_active !== false && (user?.role !== "professional" || p.user === user.id),
        );
        if (user?.role === "professional" && !professionals.length) {
          return (
            <section className="card">
              <h1>Agendamento</h1>
              <p role="alert">Sua conta não tem uma agenda ativa. Peça ao dono da barbearia para conferir o vínculo.</p>
            </section>
          );
        }
        const services = data.services.filter((s) => s.is_active !== false &&
          (user?.role !== "professional" || eligibleProfessionals(s, professionals).length > 0));
        // Trocar de agenda descarta a seleção. Verificar o cliente por código preserva o horário.
        return (
          <Flow
            key={staff ? user.role + "-" + user.id : "customer"}
            catalog={{ services, professionals }}
            timeZone={tenant.tenant.timezone}
            horizonDays={tenant.tenant.booking_horizon_days}
            verify={tenant.tenant.customer_verification}
          />
        );
      }}
    </SessionGate>
  );
}

function Flow({
  catalog,
  timeZone,
  horizonDays,
  verify,
}: {
  verify: boolean;
  catalog: Catalog;
  timeZone: string;
  horizonDays: number;
}) {
  const [service, setService] = useState<Service | null>(null);
  // `null`: ainda não escolheu; `ANY`: qualquer um que atenda (a API junta as agendas).
  const [professional, setProfessional] = useState<Professional | typeof ANY | null>(null);
  const [slot, setSlot] = useState<Slot | null>(null);
  const [step, setStep] = useState<Step>("service");

  const candidates = service ? eligibleProfessionals(service, catalog.professionals) : [];
  // Com um profissional só, a tela de escolha não aparece (critério da #17).
  const askProfessional = candidates.length > 1;
  const steps: Step[] = askProfessional
    ? ["service", "professional", "time", "details"]
    : ["service", "time", "details"];
  const labels = steps.map((s) => STEP_LABELS[s]);

  function chooseService(next: Service) {
    const who = eligibleProfessionals(next, catalog.professionals);
    setService(next);
    setSlot(null);
    if (who.length === 1) {
      setProfessional(who[0] ?? null);
      setStep("time");
    } else {
      setProfessional(null);
      setStep(who.length ? "professional" : "service");
    }
  }

  function chooseProfessional(next: Professional | typeof ANY) {
    setProfessional(next);
    setSlot(null);
    setStep("time");
  }

  function back() {
    const i = steps.indexOf(step);
    const previous = steps[i - 1];
    if (previous) setStep(previous);
  }

  function restart() {
    setService(null);
    setProfessional(null);
    setSlot(null);
    setStep("service");
  }

  return (
    <section className="card">
      <Steps labels={labels} current={steps.indexOf(step)} />

      {step === "service" && (
        <>
          <h1>O que vai ser hoje?</h1>
          {catalog.services.length === 0 && (
            <p className="muted">A barbearia ainda não cadastrou serviços para agendar por aqui.</p>
          )}
          {service && candidates.length === 0 && (
            <p className="alert" role="alert">
              Ninguém atende {service.name} no momento. Escolha outro serviço.
            </p>
          )}
          <ul className="options">
            {catalog.services.map((s) => (
              <li key={s.id}>
                <button
                  type="button"
                  className={`option${service?.id === s.id ? " option--selected" : ""}`}
                  onClick={() => chooseService(s)}
                >
                  <strong>{s.name}</strong>
                  <span className="muted">
                    {formatDuration(s.duration_minutes)} · {formatPrice(s.price)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      {step === "professional" && service && (
        <>
          <h1>Com quem?</h1>
          <ul className="options">
            <li>
              <button
                type="button"
                className={`option${professional === ANY ? " option--selected" : ""}`}
                onClick={() => chooseProfessional(ANY)}
              >
                <strong>Qualquer profissional</strong>
                <span className="muted">mais horários</span>
              </button>
            </li>
            {candidates.map((p) => (
              <li key={p.id}>
                <button
                  type="button"
                  className={`option${
                    professional !== ANY && professional?.id === p.id ? " option--selected" : ""
                  }`}
                  onClick={() => chooseProfessional(p)}
                >
                  <strong>{p.display_name}</strong>
                </button>
              </li>
            ))}
          </ul>
          <button type="button" className="button button--ghost" onClick={back}>
            Voltar
          </button>
        </>
      )}

      {step === "time" && service && professional && (
        <>
          <h1>Quando fica bom?</h1>
          <p className="muted">
            {service.name} · {formatDuration(service.duration_minutes)}
            {professional !== ANY && ` · com ${professional.display_name}`}
          </p>
          <SlotPicker
            service={service.id}
            professional={professional === ANY ? undefined : professional.id}
            timeZone={timeZone}
            horizonDays={horizonDays}
            value={slot}
            onChange={(next) => {
              setSlot(next);
              setStep("details");
            }}
          />
          <button type="button" className="button button--ghost" onClick={back}>
            Voltar
          </button>
        </>
      )}

      {step === "details" && service && professional && slot && (
        <BookingDetails verify={verify}
          service={service}
          professional={
            professional === ANY
              ? (catalog.professionals.find((p) => p.id === slot.professional) ?? null)
              : professional
          }
          slot={slot}
          timeZone={timeZone}
          onBack={back}
          onRestart={restart}
        />
      )}
    </section>
  );
}

const STEP_LABELS: Record<Step, string> = {
  service: "Serviço",
  professional: "Profissional",
  time: "Horário",
  details: "Seus dados",
};

function BookingDetails({ verify, ...props }: React.ComponentProps<typeof Details> & { verify: boolean }) {
  const { user } = useSession();
  if (verify && !user) {
    return (
      <>
        <h1>Confirme seu WhatsApp</h1>
        <p>{props.service.name} · {formatLongDate(props.slot.start, props.timeZone)} às {formatTime(props.slot.start, props.timeZone)}</p>
        <PhoneAccess booking />
        <div className="actions"><button className="button button--ghost" onClick={props.onBack}>Voltar aos horários</button></div>
      </>
    );
  }
  return <Details key={user?.id ?? "anonymous"} {...props} user={verify && user ? user : undefined} />;
}

function Details({
  user,
  service,
  professional,
  slot,
  timeZone,
  onBack,
  onRestart,
}: {
  service: Service;
  professional: Professional | null;
  slot: Slot;
  timeZone: string;
  onBack: () => void;
  onRestart: () => void;
  user?: User;
}) {
  // O link pertence ao formulário desta sessão. Ao sair, o componente é
  // desmontado e até uma resposta tardia perde o acesso à tela.
  const [done, setDone] = useState<BookingResult | null>(null);
  const verified = user?.role === "client";
  const [name, setName] = useState(verified ? user.name : "");
  const [phone, setPhone] = useState(verified ? user.phone : "");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  // Uma resposta perdida pode levar ao reenvio do formulário sem nenhuma edição.
  const intent = useRef<{ body: string; key: string } | null>(null);
  const normalized = normalizePhone(phone);
  const valid = E164.test(normalized) && name.trim().length > 0;

  if (done) {
    return (
      <Confirmation result={done} service={service} professional={professional}
        timeZone={timeZone} onRestart={onRestart} />
    );
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid) {
      setError("Informe seu nome e um WhatsApp válido, com DDD.");
      return;
    }
    setPending(true);
    setError(null);
    try {
      const body = {
        professional: slot.professional,
        service: service.id,
        start: slot.start,
        phone: normalized,
        name: name.trim(),
      };
      const serialized = JSON.stringify(body);
      if (intent.current?.body !== serialized) {
        intent.current = { body: serialized, key: crypto.randomUUID() };
      }
      setDone(await createBooking(body, intent.current.key));
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      <h1>Quase lá</h1>
      <dl className="summary">
        <div>
          <dt>Quando</dt>
          <dd>
            {formatLongDate(slot.start, timeZone)} · {formatTime(slot.start, timeZone)}–
            {formatTime(slot.end, timeZone)}
          </dd>
        </div>
        <div>
          <dt>Serviço</dt>
          <dd>
            {service.name} · {formatDuration(service.duration_minutes)} · {formatPrice(service.price)}
          </dd>
        </div>
        {professional && (
          <div>
            <dt>Com</dt>
            <dd>{professional.display_name}</dd>
          </div>
        )}
      </dl>
      <form className="form" onSubmit={(event) => void onSubmit(event)} noValidate>
        <label className="field">
          <span>Seu nome</span>
          <input
            type="text"
            name="name"
            autoComplete="name"
            placeholder="Como te chamamos?"
            maxLength={120}
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
          />
        </label>
        <label className="field">
          <span>WhatsApp</span>
          <input
            type="tel"
            name="phone"
            inputMode="tel"
            autoComplete="tel"
            placeholder="(11) 99999-0000"
            value={phone}
            readOnly={verified}
            onChange={(event) => setPhone(event.target.value)}
            required
          />
        </label>
        <p className="muted">
          {verified && "WhatsApp verificado. "}A confirmação traz um link para ver, remarcar ou cancelar este horário. Pague na barbearia.
        </p>
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="button" disabled={pending || !valid}>
          {pending ? "Confirmando…" : "Confirmar agendamento"}
        </button>
        <button type="button" className="button button--ghost" onClick={onBack} disabled={pending}>
          Voltar
        </button>
      </form>
    </>
  );
}

function Confirmation({
  result,
  service,
  professional,
  timeZone,
  onRestart,
}: {
  result: BookingResult;
  service: Service;
  professional: Professional | null;
  timeZone: string;
  onRestart: () => void;
}) {
  const { booking } = result;
  const token = result.kind === "created" ? result.booking.token : null;
  const path = token ? `/r/${token}` : null;
  const url = path ? `${window.location.origin}${path}` : null;
  const [copied, setCopied] = useState<"ok" | "fail" | null>(null);

  async function copy() {
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      setCopied("ok");
    } catch {
      setCopied("fail");
    }
  }

  return (
    <>
      <h1>{result.kind === "created" ? "Agendado!" : "Já estava marcado"}</h1>
      <p>
        {formatLongDate(booking.start, timeZone)} às {formatTime(booking.start, timeZone)}
        {professional && ` com ${professional.display_name}`} · {service.name}
      </p>
      {path && url ? (
        <>
          <p>
            Guarde este link: é por ele que você vê, remarca ou cancela o horário. Ele continua
            valendo mesmo depois de remarcar.
          </p>
          <p className="link-box">
            <Link to={path}>{url}</Link>
          </p>
          <div className="actions">
            <button type="button" className="button" onClick={() => void copy()}>
              Copiar link
            </button>
            <Link to={path} className="button button--ghost">
              Ver meu horário
            </Link>
          </div>
          {copied === "ok" && <p className="muted">Link copiado.</p>}
          {copied === "fail" && (
            <p className="muted">Não deu para copiar sozinho: segure no link e copie.</p>
          )}
        </>
      ) : (
        <p className="muted">
          Esse horário já estava marcado. Para receber o link, abra <Link to="/meus-horarios">Meus horários</Link> ou fale com a barbearia.
        </p>
      )}
      <button type="button" className="button button--ghost" onClick={onRestart}>
        Fazer outro agendamento
      </button>
    </>
  );
}
