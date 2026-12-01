import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type Tenant = components["schemas"]["Tenant"];
export type User = components["schemas"]["User"];
export type Role = components["schemas"]["RoleEnum"];

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS", "TRACE"]);

export function readCookie(name: string): string | undefined {
  const prefix = `${name}=`;
  for (const part of document.cookie.split("; ")) {
    if (part.startsWith(prefix)) return decodeURIComponent(part.slice(prefix.length));
  }
  return undefined;
}

// O Django exige o token CSRF (cookie `csrftoken`, legível pela SPA) no header de todo
// método que escreve. `GET /api/v1/auth/csrf` garante o cookie antes do primeiro POST.
const csrf: Middleware = {
  onRequest({ request }) {
    if (SAFE_METHODS.has(request.method)) return undefined;
    const token = readCookie("csrftoken");
    if (token) request.headers.set("X-CSRFToken", token);
    return request;
  },
};

// Mesma origem da SPA: em dev o Vite repassa `/api` ao Django; em hml/prod é o proxy.
// O cookie de sessão não tem `Domain`, então ele só vale no host da barbearia.
export const api = createClient<paths>({ baseUrl: "", credentials: "same-origin" });
api.use(csrf);

export async function ensureCsrfCookie(): Promise<void> {
  if (readCookie("csrftoken")) return;
  await api.GET("/api/v1/auth/csrf");
}
