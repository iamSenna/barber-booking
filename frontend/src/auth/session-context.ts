import { createContext, useContext } from "react";

import type { User } from "../api/client";

export interface Session {
  /** `undefined` enquanto `GET /auth/me` não respondeu; `null` sem sessão. */
  user: User | null | undefined;
  /** Resolve com a mensagem de erro para mostrar, ou `null` quando entrou. */
  login: (phone: string, password: string) => Promise<string | null>;
  logout: () => Promise<void>;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession fora de <SessionProvider>");
  return session;
}
