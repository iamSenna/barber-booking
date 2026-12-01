import { createContext, useContext } from "react";

import type { Tenant } from "../api/client";

export type TenantState =
  | { status: "loading" }
  | { status: "tenant"; tenant: Tenant }
  // Host da plataforma (`localhost`, `admin.<dominio>`): não há barbearia para mostrar.
  | { status: "platform" }
  // Subdomínio sem barbearia ativa (404 `tenant_not_found`).
  | { status: "not-found" }
  // API fora, lenta ou respondendo algo inesperado: dá para tentar de novo.
  | { status: "error"; message: string };

export const TenantContext = createContext<TenantState>({ status: "loading" });

export function useTenant(): TenantState {
  return useContext(TenantContext);
}
