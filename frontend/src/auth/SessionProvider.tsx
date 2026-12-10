import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { api, ensureCsrfCookie, type User } from "../api/client";
import { normalizePhone } from "./phone";
import { SessionContext, type Session, type SessionStatus } from "./session-context";

const LOGIN_ERROR = "Não deu para entrar agora. Tente de novo em instantes.";
const LOGOUT_ERROR = "Não deu para sair agora. Tente de novo em instantes.";

interface State {
  status: SessionStatus;
  user: User | null;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "idle", user: null });
  // Cada mudança de sessão (login, logout, releitura) avança a geração; uma resposta de
  // `GET /auth/me` disparada antes não sobrescreve o que veio depois.
  const generation = useRef(0);
  // Só lê a sessão quando uma tela pede (o painel): `/` e `/r/:token` não chamam `/auth/me`.
  const requested = useRef(false);

  const refresh = useCallback(async () => {
    requested.current = true;
    const mine = ++generation.current;
    setState((prev) => (prev.status === "idle" ? { status: "loading", user: null } : prev));
    let next: State;
    try {
      const { data, response } = await api.GET("/api/v1/auth/me");
      if (data) next = { status: "ready", user: data };
      // 403 é "sem sessão" (ou sessão de outro host, que o back já encerrou): anônimo.
      else if (response.status === 403 || response.status === 401) {
        next = { status: "ready", user: null };
      } else next = { status: "error", user: null };
    } catch {
      next = { status: "error", user: null };
    }
    if (mine === generation.current) setState(next);
  }, []);

  useEffect(() => {
    // Outra aba entrou ou saiu no mesmo host: ao voltar para esta, relê a sessão (só se
    // ela já foi lida alguma vez e se a pessoa ainda está no painel: quem saiu para `/` ou
    // `/r/:token` não gera `GET /auth/me` ao voltar para a aba).
    const onVisible = () => {
      if (document.visibilityState !== "visible" || !requested.current) return;
      if (!window.location.pathname.startsWith("/painel")) return;
      void refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [refresh]);

  const login = useCallback(
    async (phone: string, password: string) => {
      const normalized = normalizePhone(phone);
      if (!normalized) return "Informe o telefone.";
      try {
        await ensureCsrfCookie();
        const { data, error, response } = await api.POST("/api/v1/auth/login", {
          body: { phone: normalized, password },
        });
        if (data) {
          generation.current += 1;
          setState({ status: "ready", user: data });
          return null;
        }
        if (response.status === 429) {
          return "Muitas tentativas. Espere um minuto e tente de novo.";
        }
        return error?.detail ?? LOGIN_ERROR;
      } catch {
        // A resposta pode ter se perdido depois de o servidor abrir a sessão: confere.
        await refresh();
        return LOGIN_ERROR;
      }
    },
    [refresh],
  );

  const logout = useCallback(async () => {
    try {
      const { response } = await api.POST("/api/v1/auth/logout");
      // 204: saiu. 403: já não havia sessão. Qualquer outra coisa: a sessão continua.
      if (!response.ok && response.status !== 403) return LOGOUT_ERROR;
    } catch {
      return LOGOUT_ERROR;
    }
    generation.current += 1;
    setState({ status: "ready", user: null });
    return null;
  }, []);

  const session = useMemo<Session>(
    () => ({ ...state, login, logout, refresh }),
    [state, login, logout, refresh],
  );

  return <SessionContext value={session}>{children}</SessionContext>;
}
