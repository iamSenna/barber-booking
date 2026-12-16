import { useEffect, useState } from "react";
import { api, ensureCsrfCookie } from "../api/client";
import type { components } from "../api/schema";
import { call, callEmpty } from "../booking/api";

type Chat = components["schemas"]["Thread"];
const reasons: Record<string, string> = {
  customer: "Cliente pediu atendimento",
  identity: "Verifique o titular do número",
  budget: "Limite de uso atingido",
  stale: "Mensagem atrasada",
  model_error: "Modelo indisponível",
  delivery: "Verifique a entrega anterior",
  interrupted: "Processamento interrompido",
  disabled: "Agente desativado",
  staff: "Com a equipe",
};
const deliveries: Record<string, string> = {
  accepted: "Aceita pelo provedor", delivered: "Entregue", unknown: "Entrega incerta",
  failed: "Falha no envio", expired: "Expirada", revoked: "Envio suspenso",
};

export function Conversas({ userId }: { userId: number }) {
  const [page, setPage] = useState(1);
  const [version, refresh] = useState(0);
  const [data, setData] = useState<components["schemas"]["PaginatedThreadList"]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    call(() => api.GET("/api/v1/conversations", { params: { query: { page } } }))
      .then((result) => { if (active) setData(result); })
      .catch(() => { if (active) setError("Não foi possível consultar as conversas."); });
    return () => { active = false; };
  }, [page, version]);

  function reload(next = page) {
    setError("");
    setData(undefined);
    setPage(next);
    refresh((v) => v + 1);
  }

  async function control(chat: Chat, action: "take" | "resume") {
    setBusy(true);
    try {
      await ensureCsrfCookie();
      await callEmpty(() => api.POST("/api/v1/conversations/{id}/control", {
        params: { path: { id: chat.id } }, body: { action, revision: chat.revision },
      }));
      reload();
    } catch {
      setError("Não foi possível alterar o atendimento. Atualize a lista e confira quem assumiu.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="conversas">
      <div className="catalog__head">
        <h2>WhatsApp</h2>
        <button className="button button--ghost" disabled={busy} onClick={() => reload()}>Atualizar</button>
      </div>
      <p className="muted">Assuma a conversa aqui e responda pelo WhatsApp da barbearia. A automação só volta quando a equipe autorizar.</p>
      {error && <p className="alert" role="alert">{error}</p>}
      {!data && !error && <p role="status">Consultando conversas…</p>}
      {data?.count === 0 && <p>Nenhuma conversa até agora.</p>}
      {data?.results.map((chat) => (
        <article className="card" key={chat.id}>
          <strong>{chat.sender}</strong>
          <p>{chat.assigned_to === userId ? "Com você" : reasons[chat.paused] ?? "Agente ativo"}</p>
          {chat.recent.slice().reverse().map((entry, i) => (
            <div className="conversas__turno" key={i}>
              <small className="muted">{new Date(entry.created_at).toLocaleString("pt-BR")}</small>
              <p>{entry.message}</p>
              {entry.answer && <p className="muted">Agente · {deliveries[entry.delivery] ?? "Envio pendente"}<br />{entry.answer}</p>}
            </div>
          ))}
          <div className="conversas__acoes">
            {chat.assigned_to !== userId && <button className="button" disabled={busy}
              onClick={() => void control(chat, "take")}>Assumir conversa</button>}
            {chat.paused && <button className="button button--ghost" disabled={busy}
              onClick={() => void control(chat, "resume")}>Devolver ao agente</button>}
          </div>
        </article>
      ))}
      <div className="conversas__acoes">
        {page > 1 && <button className="button button--ghost" disabled={busy} onClick={() => reload(page - 1)}>Anterior</button>}
        {data?.next && <button className="button button--ghost" disabled={busy} onClick={() => reload(page + 1)}>Próxima</button>}
      </div>
    </section>
  );
}
