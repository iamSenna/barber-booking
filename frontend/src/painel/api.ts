// O que o painel da equipe pede à API (sessão de equipe, #18). O `token` do link do
// cliente nunca vem na lista: só `getBookingWithToken` o busca, na hora de reenviar.
import { api, ensureCsrfCookie } from "../api/client";
import type { components } from "../api/schema";
import { call, callEmpty, type Booking, type BookingWithToken } from "../booking/api";

export interface BookingQuery {
  /** ISO 8601 com fuso, inclusive. */
  from: string;
  /** ISO 8601 com fuso, exclusive. */
  to: string;
  professional?: number;
  status?: Booking["status"];
}

/** Todas as reservas do intervalo: percorre as páginas (50 por vez) até acabar. */
export async function listBookings(query: BookingQuery): Promise<Booking[]> {
  const all: Booking[] = [];
  for (let page = 1; ; page += 1) {
    const data = await call(() =>
      api.GET("/api/v1/bookings", {
        params: {
          query: {
            from: query.from,
            to: query.to,
            page,
            ...(query.professional ? { professional: query.professional } : {}),
            ...(query.status ? { status: query.status } : {}),
          },
        },
      }),
    );
    all.push(...data.results);
    if (!data.next || data.results.length === 0) return all;
  }
}

export function getBookingWithToken(id: number): Promise<BookingWithToken> {
  return call(() => api.GET("/api/v1/bookings/{id}", { params: { path: { id: String(id) } } }));
}

export async function cancelBookingAsStaff(id: number): Promise<Booking> {
  await ensureCsrfCookie();
  return call(() => api.POST("/api/v1/bookings/{id}/cancel", { params: { path: { id: String(id) } } }));
}

// --- bloqueios e janelas especiais (exceções de disponibilidade, #13) ---------------------
export type AvailabilityException = components["schemas"]["AvailabilityException"];
export type Availability = components["schemas"]["Availability"];
export type ServiceBody = components["schemas"]["Service"];
export type ServicePatch = components["schemas"]["PatchedService"];
export type ProfessionalBody = components["schemas"]["Professional"];
export type ProfessionalPatch = components["schemas"]["PatchedProfessional"];

export interface ExceptionQuery {
  /** `AAAA-MM-DD`, inclusive. */
  from: string;
  /** `AAAA-MM-DD`, inclusive. */
  to: string;
  professional?: number;
}

export function listExceptions(query: ExceptionQuery): Promise<AvailabilityException[]> {
  return call(() =>
    api.GET("/api/v1/scheduling/availability-exceptions", {
      params: {
        query: {
          from: query.from,
          to: query.to,
          ...(query.professional ? { professional: query.professional } : {}),
        },
      },
    }),
  );
}

export async function createException(
  body: Omit<AvailabilityException, "id">,
): Promise<AvailabilityException> {
  await ensureCsrfCookie();
  return call(() => api.POST("/api/v1/scheduling/availability-exceptions", { body: body as AvailabilityException }));
}

export async function deleteException(id: number): Promise<void> {
  await ensureCsrfCookie();
  return callEmpty(() =>
    api.DELETE("/api/v1/scheduling/availability-exceptions/{id}", {
      params: { path: { id: String(id) } },
    }),
  );
}

// --- semana padrão ------------------------------------------------------------------------

export function listAvailabilities(professional?: number): Promise<Availability[]> {
  return call(() =>
    api.GET("/api/v1/scheduling/availabilities", {
      params: { query: professional ? { professional } : {} },
    }),
  );
}

export async function createAvailability(body: Omit<Availability, "id">): Promise<Availability> {
  await ensureCsrfCookie();
  return call(() => api.POST("/api/v1/scheduling/availabilities", { body: body as Availability }));
}

export async function updateAvailability(
  id: number,
  body: Pick<Availability, "start" | "end">,
): Promise<Availability> {
  await ensureCsrfCookie();
  return call(() =>
    api.PATCH("/api/v1/scheduling/availabilities/{id}", {
      params: { path: { id: String(id) } },
      body,
    }),
  );
}

export async function deleteAvailability(id: number): Promise<void> {
  await ensureCsrfCookie();
  return callEmpty(() =>
    api.DELETE("/api/v1/scheduling/availabilities/{id}", {
      params: { path: { id: String(id) } },
    }),
  );
}

// --- catálogo (só dono; sem DELETE: desativa com `is_active=false`) -----------------------

export async function createService(body: Omit<ServiceBody, "id" | "is_restricted">) {
  await ensureCsrfCookie();
  return call(() => api.POST("/api/v1/catalog/services", { body: body as ServiceBody }));
}

export async function updateService(id: number, body: ServicePatch) {
  await ensureCsrfCookie();
  return call(() =>
    api.PATCH("/api/v1/catalog/services/{id}", { params: { path: { id: String(id) } }, body }),
  );
}

export async function createProfessional(body: Omit<ProfessionalBody, "id">) {
  await ensureCsrfCookie();
  return call(() => api.POST("/api/v1/catalog/professionals", { body: body as ProfessionalBody }));
}

export async function updateProfessional(id: number, body: ProfessionalPatch) {
  await ensureCsrfCookie();
  return call(() =>
    api.PATCH("/api/v1/catalog/professionals/{id}", { params: { path: { id: String(id) } }, body }),
  );
}

export type LinkDelivery = components["schemas"]["LinkDelivery"];

export function getLinkStatus(id: number): Promise<LinkDelivery> {
  return call(() =>
    api.GET("/api/v1/bookings/{id}/send-link", { params: { path: { id: String(id) } } }),
  );
}

export async function sendBookingLink(id: number, key: string): Promise<LinkDelivery> {
  await ensureCsrfCookie();
  return call(() =>
    api.POST("/api/v1/bookings/{id}/send-link", {
      params: { path: { id: String(id) }, header: { "Idempotency-Key": key } },
    }),
  );
}
