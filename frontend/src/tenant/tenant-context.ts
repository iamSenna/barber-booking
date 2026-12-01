import { createContext, useContext } from "react";

import type { Tenant } from "../api/client";

export type TenantState =
  | { status: "loading" }
  | { status: "tenant"; tenant: Tenant }
  // Host da plataforma (`localhost`, `admin.<dominio>`): não há barbearia para mostrar.
  | { status: "platform" }
  | { status: "error"; message: string };

export const TenantContext = createContext<TenantState>({ status: "loading" });

export function useTenant(): TenantState {
  return useContext(TenantContext);
}
