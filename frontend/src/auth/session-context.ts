import { createContext, useContext } from "react";

import type { User } from "../api/client";

export type SessionStatus = "idle" | "loading" | "ready" | "error";

export interface Session {
  /** `idle` até alguém (o `SessionGate`) pedir a sessão; `loading` até o primeiro `GET /auth/me`; `error` quando ele falhou (não é "sem sessão"). */
  status: SessionStatus;
  /** Conta logada, ou `null` sem sessão. Só vale com `status === "ready"`. */
  user: User | null;
  /** Resolve com a mensagem de erro para mostrar, ou `null` quando entrou. */
  login: (phone: string, password: string) => Promise<string | null>;
  /** Resolve com a mensagem de erro, ou `null` quando a sessão acabou no servidor. */
  logout: () => Promise<string | null>;
  /** Relê `GET /auth/me` (botão "tentar de novo", volta de outra aba). */
  refresh: () => Promise<void>;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession fora de <SessionProvider>");
  return session;
}
