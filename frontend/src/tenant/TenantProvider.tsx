import { useEffect, useState, type ReactNode } from "react";

import { api, errorCode } from "../api/client";
import { applyTheme } from "../theme/applyTheme";
import { TenantContext, type TenantState } from "./tenant-context";

async function loadTenant(): Promise<TenantState> {
  try {
    const { data, error, response } = await api.GET("/api/v1/tenant");
    if (data) return { status: "tenant", tenant: data };
    if (response.status === 404) {
      // Só o 404 que se declara da plataforma é plataforma. Um 404 de barbearia inexistente
      // ou inativa (`tenant_not_found`), ou de uma API antiga sem esta rota, não é.
      return errorCode(error) === "platform_host" ? { status: "platform" } : { status: "not-found" };
    }
    return { status: "error", message: `A API respondeu ${response.status}.` };
  } catch (cause) {
    const timeout = cause instanceof DOMException && cause.name === "TimeoutError";
    return {
      status: "error",
      message: timeout ? "A API demorou demais para responder." : "Não deu para falar com a API.",
    };
  }
}

export function TenantProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<TenantState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    void loadTenant().then((next) => {
      // Nada é aplicado por um efeito já cancelado (StrictMode monta duas vezes).
      if (cancelled) return;
      if (next.status === "tenant") {
        applyTheme(next.tenant.theme);
        document.title = next.tenant.name;
      }
      setState(next);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return <TenantContext value={state}>{children}</TenantContext>;
}
