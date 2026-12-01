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

// Uma requisição que trava não pode deixar a SPA em branco: depois do limite ela rejeita
// (`TimeoutError`) e quem chamou mostra um estado com "tentar de novo".
export const REQUEST_TIMEOUT_MS = 15_000;

function fetchWithTimeout(input: Request): Promise<Response> {
  return fetch(input, { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) });
}

// Mesma origem da SPA: em dev o Vite repassa `/api` ao Django; em hml/prod é o proxy.
// O cookie de sessão não tem `Domain`, então ele só vale no host da barbearia.
export const api = createClient<paths>({
  baseUrl: "",
  credentials: "same-origin",
  fetch: fetchWithTimeout,
});
api.use(csrf);

/** Corpo `{detail, code?}` de uma resposta de erro, quando a API mandou um. */
export function errorCode(error: unknown): string | undefined {
  if (typeof error === "object" && error !== null && "code" in error) {
    const code = (error as { code?: unknown }).code;
    return typeof code === "string" ? code : undefined;
  }
  return undefined;
}

export async function ensureCsrfCookie(): Promise<void> {
  if (readCookie("csrftoken")) return;
  await api.GET("/api/v1/auth/csrf");
}
