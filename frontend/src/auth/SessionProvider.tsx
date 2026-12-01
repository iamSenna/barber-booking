import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, ensureCsrfCookie, type User } from "../api/client";
import { normalizePhone } from "./phone";
import { SessionContext, type Session } from "./session-context";

const GENERIC_ERROR = "Não deu para entrar agora. Tente de novo em instantes.";

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      // 403 sem sessão (ou sessão de outro host, que o back encerra) → anônimo.
      const { data } = await api.GET("/api/v1/auth/me").catch(() => ({ data: undefined }));
      if (!cancelled) setUser(data ?? null);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (phone: string, password: string) => {
    const normalized = normalizePhone(phone);
    if (!normalized) return "Informe o telefone.";
    try {
      await ensureCsrfCookie();
      const { data, error, response } = await api.POST("/api/v1/auth/login", {
        body: { phone: normalized, password },
      });
      if (data) {
        setUser(data);
        return null;
      }
      if (response.status === 429) {
        return "Muitas tentativas. Espere um minuto e tente de novo.";
      }
      return error?.detail ?? GENERIC_ERROR;
    } catch {
      return GENERIC_ERROR;
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.POST("/api/v1/auth/logout");
    } finally {
      setUser(null);
    }
  }, []);

  const session = useMemo<Session>(() => ({ user, login, logout }), [user, login, logout]);

  return <SessionContext value={session}>{children}</SessionContext>;
}
