// O que o fluxo do cliente (#17) e a tela "Meu horário" pedem à API, com os erros já
// traduzidos para uma frase. Tudo tipado pelo `schema.d.ts` gerado do OpenAPI.
import { api, ensureCsrfCookie, errorCode } from "../api/client";
import type { components } from "../api/schema";

export type Service = components["schemas"]["Service"];
export type Professional = components["schemas"]["Professional"];
export type Slot = components["schemas"]["Slot"];
export type PublicBooking = components["schemas"]["PublicBooking"];
type PublicBookingWithToken = components["schemas"]["PublicBookingWithToken"];
export type Booking = components["schemas"]["Booking"];
export type BookingWithToken = components["schemas"]["BookingWithToken"];
export type BookingRepetida = components["schemas"]["BookingRepetida"];

export interface Catalog {
  services: Service[];
  professionals: Professional[];
}

export const NETWORK_ERROR = "Sem resposta da barbearia agora. Confira a conexão e tente de novo.";

/** Erro da API para o cliente ler: a frase e o `code` (quando houve), para a tela decidir. */
export class ApiFailure extends Error {
  readonly code: string | undefined;
  readonly status: number;
  /** Erros de validação por campo (400 do DRF: `{campo: ["frase"]}`); vazio nos demais casos. */
  readonly fields: Record<string, string>;

  constructor(
    message: string,
    code: string | undefined,
    status: number,
    fields: Record<string, string> = {},
  ) {
    super(message);
    this.code = code;
    this.status = status;
    this.fields = fields;
  }
}

/** Os erros por campo de um 400 (`{}` para qualquer outro erro). Um erro sem campo
 *  (`non_field_errors`, lista solta) vem na chave `non_field_errors`. */
export function fieldErrors(error: unknown): Record<string, string> {
  return error instanceof ApiFailure ? error.fields : {};
}

function parseFields(error: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  if (Array.isArray(error)) {
    const text = error.filter((m): m is string => typeof m === "string").join(" ");
    if (text) out.non_field_errors = text;
    return out;
  }
  if (typeof error !== "object" || error === null) return out;
  for (const [key, value] of Object.entries(error)) {
    if (key === "detail" || key === "code") continue;
    const messages = Array.isArray(value) ? value : [value];
    const text = messages.filter((m): m is string => typeof m === "string").join(" ");
    if (text) out[key] = text;
  }
  return out;
}

// Mensagens próprias só onde a da API fala em termos de sistema; o resto usa o `detail`.
const MESSAGES: Record<string, string> = {
  horario_indisponivel: "Esse horário acabou de ser ocupado. Escolha outro.",
  horario_fora_da_agenda: "Esse horário não está mais disponível. Escolha outro.",
  servico_nao_atendido: "Esse serviço não está disponível com esse profissional agora.",
  telefone_de_equipe: "Esse telefone é de alguém da equipe. Para marcar, use o painel.",
  token_invalido: "Este link não vale mais: a reserva já passou ou não existe.",
};

function failure(response: Response, error: unknown): ApiFailure {
  const code = errorCode(error);
  if (response.status === 429) {
    const seconds = Number(response.headers?.get("Retry-After"));
    const wait = Number.isSafeInteger(seconds) && seconds > 0
      ? seconds % 60 === 0 ? (seconds === 60 ? "1 minuto" : (seconds / 60) + " minutos") : seconds + " s"
      : null;
    const advice = wait ? "Tente novamente em " + wait + "." : "Tente novamente mais tarde.";
    return new ApiFailure("Muitos pedidos em pouco tempo. " + advice, "rate_limit", 429);
  }
  if (code && MESSAGES[code]) return new ApiFailure(MESSAGES[code], code, response.status);
  const detail =
    typeof error === "object" && error !== null && "detail" in error
      ? (error as { detail?: unknown }).detail
      : undefined;
  if (typeof detail === "string") return new ApiFailure(detail, code, response.status);
  if (response.status === 400) {
    const fields = parseFields(error);
    const first = Object.values(fields)[0];
    const message = first && Object.keys(fields).length === 1 ? first : "Confira os dados e tente de novo.";
    return new ApiFailure(message, code, 400, fields);
  }
  return new ApiFailure("Algo deu errado por aqui. Tente de novo.", code, response.status);
}

/** Uma chamada da API que, em vez de `{data, error}`, resolve com o dado ou rejeita com
 *  `ApiFailure` (falha de rede e timeout viram `NETWORK_ERROR`). */
export async function call<T>(
  request: () => Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result: { data?: T; error?: unknown; response: Response };
  try {
    result = await request();
  } catch {
    throw new ApiFailure(NETWORK_ERROR, "network", 0);
  }
  if (result.data !== undefined) return result.data;
  throw failure(result.response, result.error);
}

/** Como `call`, para respostas sem corpo (204 do DELETE): rejeita com `ApiFailure` se falhar. */
export async function callEmpty(
  request: () => Promise<{ error?: unknown; response: Response }>,
): Promise<void> {
  let result: { error?: unknown; response: Response };
  try {
    result = await request();
  } catch {
    throw new ApiFailure(NETWORK_ERROR, "network", 0);
  }
  if (!result.response.ok) throw failure(result.response, result.error);
}

export async function loadCatalog(): Promise<Catalog> {
  const [services, professionals] = await Promise.all([
    call(() => api.GET("/api/v1/catalog/services")),
    call(() => api.GET("/api/v1/catalog/professionals")),
  ]);
  return { services, professionals };
}

/** Quem atende `service` hoje: a lista pública já vem só com os ativos. */
export function eligibleProfessionals(service: Service, professionals: Professional[]) {
  if (!service.is_restricted) return professionals;
  const allowed = new Set(service.professional_ids ?? []);
  return professionals.filter((p) => allowed.has(p.id));
}

export function loadSlots(service: number, day: string, professional?: number): Promise<Slot[]> {
  return call(() =>
    api.GET("/api/v1/slots", {
      params: { query: { service, day, ...(professional ? { professional } : {}) } },
    }),
  ).then((data) => data.slots);
}

/** Dias (`AAAA-MM-DD`) com atendimento até o fim do horizonte, para o seletor desabilitar o resto. */
export function loadDays(service: number, professional?: number): Promise<string[]> {
  return call(() =>
    api.GET("/api/v1/slots/days", {
      params: { query: { service, ...(professional ? { professional } : {}) } },
    }),
  ).then((data) => data.days);
}

export interface BookingRequest {
  professional: number;
  service: number;
  start: string;
  phone: string;
  name: string;
}

export type BookingResult =
  | { kind: "created"; booking: PublicBookingWithToken }
  // 200: o mesmo pedido já estava feito; a API não devolve outro link (ADR 0005, item 3).
  | { kind: "repeated"; booking: BookingRepetida };

export async function createBooking(body: BookingRequest, key: string): Promise<BookingResult> {
  await ensureCsrfCookie();
  let result;
  try {
    result = await api.POST("/api/v1/bookings", { body, headers: { "Idempotency-Key": key } });
  } catch {
    throw new ApiFailure(NETWORK_ERROR, "network", 0);
  }
  const { data, error, response } = result;
  if (data && response.status === 201) return { kind: "created", booking: data as PublicBookingWithToken };
  if (data && response.status === 200) return { kind: "repeated", booking: data as BookingRepetida };
  throw failure(response, error);
}

export function getBooking(token: string): Promise<PublicBooking> {
  return call(() => api.GET("/api/v1/bookings/r/{token}", { params: { path: { token } } }));
}

export async function cancelBooking(token: string, bookingId: number, key: string): Promise<PublicBooking> {
  await ensureCsrfCookie();
  return call(() =>
    api.POST("/api/v1/bookings/r/{token}/cancel", {
      params: { path: { token } },
      headers: { "Idempotency-Key": key, "Booking-Id": String(bookingId) },
    }),
  );
}

export async function rescheduleBooking(
  token: string, start: string, bookingId: number, key: string,
): Promise<PublicBookingWithToken> {
  await ensureCsrfCookie();
  return call(() =>
    api.POST("/api/v1/bookings/r/{token}/reschedule", {
      params: { path: { token } },
      headers: { "Idempotency-Key": key, "Booking-Id": String(bookingId) },
      body: { start },
    }),
  );
}

export function messageOf(error: unknown): string {
  if (error instanceof ApiFailure) return error.message;
  return "Algo deu errado por aqui. Tente de novo.";
}
