import { useEffect, useState, type ReactNode } from "react";

import { api } from "../api/client";
import { applyTheme } from "../theme/applyTheme";
import { TenantContext, type TenantState } from "./tenant-context";

export function TenantProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<TenantState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    (async () => {
      let next: TenantState;
      try {
        const { data, response } = await api.GET("/api/v1/tenant");
        if (data) {
          applyTheme(data.theme);
          document.title = data.name;
          next = { status: "tenant", tenant: data };
        } else if (response.status === 404) {
          next = { status: "platform" };
        } else {
          next = { status: "error", message: `A API respondeu ${response.status}.` };
        }
      } catch {
        next = { status: "error", message: "Não deu para falar com a API." };
      }
      if (!cancelled) setState(next);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  return <TenantContext value={state}>{children}</TenantContext>;
}
