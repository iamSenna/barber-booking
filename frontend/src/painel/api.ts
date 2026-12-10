// O que o painel da equipe pede à API (sessão de equipe, #18). O `token` do link do
// cliente nunca vem na lista: só `getBookingWithToken` o busca, na hora de reenviar.
import { api, ensureCsrfCookie } from "../api/client";
import { call, type Booking, type BookingWithToken } from "../booking/api";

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
