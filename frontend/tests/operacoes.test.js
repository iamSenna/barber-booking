import { expect, test, vi } from "vitest";
import { api } from "../src/api/client";
import { cancelBooking, createBooking, rescheduleBooking } from "../src/booking/api";

vi.mock("../src/api/client", () => ({
  api: { POST: vi.fn() },
  ensureCsrfCookie: vi.fn(),
  errorCode: vi.fn(),
}));

test("a confirmação identifica a intenção e a versão da reserva exibida", async () => {
  api.POST.mockResolvedValue({ response: { status: 201 }, data: { id: 42 } });
  const key = crypto.randomUUID();
  await createBooking({}, key);
  expect(api.POST).toHaveBeenCalledWith("/api/v1/bookings", {
    body: {}, headers: { "Idempotency-Key": key },
  });
  const change = crypto.randomUUID();
  const start = "2027-01-04T10:00:00-03:00";
  await rescheduleBooking("demo", start, 42, change);
  expect(api.POST).toHaveBeenCalledWith("/api/v1/bookings/r/{token}/reschedule", {
    params: { path: { token: "demo" } },
    headers: { "Idempotency-Key": change, "Booking-Id": "42" },
    body: { start },
  });
  const cancel = crypto.randomUUID();
  await cancelBooking("demo", 43, cancel);
  expect(api.POST).toHaveBeenCalledWith("/api/v1/bookings/r/{token}/cancel", {
    params: { path: { token: "demo" } },
    headers: { "Idempotency-Key": cancel, "Booking-Id": "43" },
  });
});
