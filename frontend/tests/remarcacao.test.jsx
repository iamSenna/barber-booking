// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter, Routes, Route } from "react-router";
import { SlotPicker } from "../src/booking/SlotPicker";
import { MyBookingPage } from "../src/pages/MyBookingPage";
import { upcomingDays } from "../src/booking/format";
import * as api from "../src/booking/api";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

vi.mock("../src/tenant/tenant-context", () => ({
  useTenant: () => ({
    status: "tenant",
    tenant: { timezone: "America/Sao_Paulo", booking_horizon_days: 5 },
  }),
}));
vi.mock("../src/booking/api", () => ({
  loadCatalog: async () => ({ services: [], professionals: [] }),
  loadDays: vi.fn(),
  loadSlots: vi.fn(),
  getBooking: vi.fn(),
  rescheduleBooking: vi.fn(),
}));

test("trocar o dia da remarcação exige escolher outro horário", async () => {
  const [, primeiro, segundo, original] = upcomingDays(5, "America/Sao_Paulo").map(d => d.key);
  const booking = {
    id: 12, status: "confirmed", service: 2, professional: 1,
    start: original + "T15:00:00-03:00", end: original + "T15:30:00-03:00",
  };
  api.loadDays.mockResolvedValue([primeiro, segundo, original]);
  api.getBooking.mockResolvedValue(booking);
  api.loadSlots.mockImplementation(async (_service, day) => [{
    professional: 1, start: day + (day === primeiro ? "T10:00:00-03:00" : "T11:00:00-03:00"),
  }]);
  api.rescheduleBooking.mockResolvedValue({
    ...booking, start: segundo + "T11:00:00-03:00", end: segundo + "T11:30:00-03:00",
  });
  render(
    <MemoryRouter initialEntries={["/r/demo"]}>
      <Routes><Route path="/r/:token" element={<MyBookingPage />} /></Routes>
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByText("Remarcar"));
  fireEvent.click(await screen.findByText("10:00"));
  expect(screen.getByRole("button", {name: /Remarcar para/}).disabled).toBe(false);
  fireEvent.click(screen.getByRole("listbox", { name: "Dia" }).querySelectorAll("button")[2]);
  const novo = await screen.findByText("11:00");
  expect(screen.getByRole("button", { name: "Escolha um horário" }).disabled).toBe(true);
  expect(api.rescheduleBooking).not.toHaveBeenCalled();
  fireEvent.click(novo);
  fireEvent.click(screen.getByRole("button", {name: /Remarcar para .*11:00/}));
  expect(api.rescheduleBooking).toHaveBeenCalledTimes(1);
  expect(api.rescheduleBooking).toHaveBeenCalledWith("demo", segundo + "T11:00:00-03:00", 12, expect.any(String));
  await screen.findByText(/^Remarcado para/);
});

test.each([1, 30])("o último dia do horizonte de %i dias está disponível", async (horizonDays) => {
  const timeZone = "America/Sao_Paulo";
  const days = upcomingDays(horizonDays + 1, timeZone);
  const last = days.at(-1).key;
  api.loadDays.mockResolvedValue([last]);
  api.loadSlots.mockResolvedValue([]);
  render(
    <SlotPicker
      service={2}
      professional={1}
      timeZone={timeZone}
      horizonDays={horizonDays}
      value={null}
      onChange={vi.fn()}
    />,
  );
  await screen.findByText(/Nenhum horário livre/);
  expect(api.loadSlots).toHaveBeenCalledWith(2, last, 1);
  expect(screen.getAllByRole("option")).toHaveLength(horizonDays + 1);
});
