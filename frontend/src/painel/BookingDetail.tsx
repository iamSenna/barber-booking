import { useState } from "react";

import { ApiFailure, messageOf, type Booking } from "../booking/api";
import { formatLongDate, formatTime } from "../booking/format";
import { STATUS_LABEL } from "./status";
import {
  cancelBookingAsStaff, getBookingWithToken, getLinkStatus, sendBookingLink, type LinkDelivery,
} from "./api";

const deliveryLabels: Record<NonNullable<LinkDelivery["state"]>, string> = {
  pending: "Pedido registrado.",
  queued: "Mensagem na fila.",
  sending: "Envio em andamento.",
  unknown: "Envio incerto. Confira com a equipe antes de enviar de novo.",
  accepted: "Mensagem aceita pelo provedor. Aguardando confirmação de entrega.",
  delivered: "Mensagem entregue.",
  expired: "O prazo de envio acabou.",
  failed: "O envio falhou.",
  revoked: "Canal desativado.",
};


interface Props {
  booking: Booking;
  serviceName: string;
  professionalName: string;
  timeZone: string;
  tenantName: string;
  onClose: () => void;
  /** A reserva foi cancelada: o pai atualiza a lista. */
  onChanged: () => void;
  /** A API respondeu 403: a sessão caiu. */
  onSessionLost: () => void;
}

export function BookingDetail(props: Props) {
  const { booking, timeZone } = props;
  const active = booking.status === "confirmed" || booking.status === "pending_payment";
  // O link do cliente só vale até o fim do horário: depois disso a API responde 404 para
  // ele, então não há o que reenviar. "Agora" é o momento em que a ficha abriu.
  const [openedAt] = useState(() => Date.now());
  const ended = Date.parse(booking.end) <= openedAt;
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const [delivery, setDelivery] = useState<LinkDelivery | null>(null);
  const [key, setKey] = useState<string | null>(null);

  async function onDelivery(send: boolean) {
    setBusy(true);
    setError(null);
    try {
      if (send) {
        // Conservar a chave se o navegador perder a resposta.
        const intent = key ?? crypto.randomUUID();
        setKey(intent);
        setDelivery(await sendBookingLink(booking.id, intent));
        setKey(null);
      } else {
        setDelivery(await getLinkStatus(booking.id));
      }
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  function fail(e: unknown) {
    if (e instanceof ApiFailure && e.status === 403) props.onSessionLost();
    setError(messageOf(e));
  }

  async function onCancel() {
    if (!confirming) {
      setConfirming(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await cancelBookingAsStaff(booking.id);
      props.onChanged();
      props.onClose();
    } catch (e) {
      setConfirming(false);
      fail(e);
      // A reserva pode ter sido cancelada mesmo assim (resposta perdida, ou outra pessoa da
      // equipe cancelou antes): a agenda recarrega e esta ficha mostra a situação atual.
      props.onChanged();
    } finally {
      setBusy(false);
    }
  }

  async function onResend() {
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      const full = await getBookingWithToken(booking.id);
      setLink(`${location.origin}/r/${full.token}`);
      // Se a consulta falhar, o link manual continua disponível.
      setDelivery(await getLinkStatus(booking.id));
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  async function onCopy() {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setError("Não deu para copiar. Selecione o link e copie à mão.");
    }
  }

  const pending = delivery?.state && ["pending", "queued", "sending", "unknown", "accepted"].includes(delivery.state);
  const digits = booking.customer.phone.replace(/\D/g, "");
  const text = link
    ? `Olá! Aqui está o link do seu horário na ${props.tenantName}: ${link}`
    : "";
  const whatsapp = `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;

  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="Reserva">
      <div className="modal__sheet card">
        <h2>{booking.customer.name || "Dados da reserva"}</h2>
        <dl className="summary">
          <div>
            <dt>Quando</dt>
            <dd>
              {formatLongDate(booking.start, timeZone)}, {formatTime(booking.start, timeZone)} às{" "}
              {formatTime(booking.end, timeZone)}
            </dd>
          </div>
          <div>
            <dt>Serviço</dt>
            <dd>{props.serviceName}</dd>
          </div>
          <div>
            <dt>Profissional</dt>
            <dd>{props.professionalName}</dd>
          </div>
          <div>
            <dt>Telefone</dt>
            <dd>{booking.customer.phone}</dd>
          </div>
          <div>
            <dt>Origem</dt>
            <dd>{{ whatsapp: "WhatsApp", painel: "Painel", link: "Site" }[booking.source]}</dd>
          </div>
          <div>
            <dt>Situação</dt>
            <dd>{STATUS_LABEL[booking.status]}</dd>
          </div>
        </dl>
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        {link && delivery?.enabled && (
          <div className="actions">
            {delivery.state && <p role="status">{deliveryLabels[delivery.state]}</p>}
            {!pending && (
              <button type="button" className="button" disabled={busy} onClick={() => void onDelivery(true)}>
                Enviar pela barbearia
              </button>
            )}
            {delivery.state && (
              <button type="button" className="button button--ghost" disabled={busy} onClick={() => void onDelivery(false)}>
                Atualizar envio
              </button>
            )}
          </div>
        )}
        {link && (
          <div className="actions">
            <p className="link-box">{link}</p>
            <button type="button" className="button" onClick={() => void onCopy()}>
              {copied ? "Link copiado" : "Copiar link"}
            </button>
            {!pending && !key && (
              <a className="button" href={whatsapp} target="_blank" rel="noreferrer">
                Enviar no WhatsApp
              </a>
            )}
          </div>
        )}
        <div className="actions">
          {active && !ended && !link && (
            <button
              type="button"
              className="button button--ghost"
              disabled={busy}
              onClick={() => void onResend()}
            >
              Reenviar link
            </button>
          )}
          {active && (
            <button
              type="button"
              className="button button--danger"
              disabled={busy}
              onClick={() => void onCancel()}
            >
              {confirming ? "Confirmar o cancelamento" : "Cancelar reserva"}
            </button>
          )}
          <button type="button" className="button button--ghost" onClick={props.onClose}>
            Fechar
          </button>
        </div>
      </div>
    </div>
  );
}
