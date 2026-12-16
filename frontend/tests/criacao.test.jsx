// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { createBooking } from "../src/booking/api";
import { BookingPage } from "../src/pages/BookingPage";

vi.mock("../src/tenant/tenant-context", () => ({
  useTenant: () => ({
    status: "tenant",
    tenant: { timezone: "America/Sao_Paulo", booking_horizon_days: 30 },
  }),
}));

vi.mock("../src/booking/api", async (importOriginal) => ({
  ...(await importOriginal()),
  loadCatalog: async () => ({
    services: [{ id: 1, name: "Corte", duration_minutes: 30, price: "35.00" }],
    professionals: [{ id: 2, display_name: "Ken" }],
  }),
  createBooking: vi.fn(),
}));

vi.mock("../src/booking/SlotPicker", () => ({
  SlotPicker: ({ onChange }) => (
    <button onClick={() => onChange({
      professional: 2, start: "2027-01-04T10:00:00-03:00", end: "2027-01-04T10:30:00-03:00",
    })}>Selecionar</button>
  ),
}));

test("reenvio mantém a chave e editar o pedido gera uma chave diferente", async () => {
  createBooking.mockRejectedValue(new Error("Sem resposta"));
  render(<MemoryRouter><BookingPage /></MemoryRouter>);
  fireEvent.click(await screen.findByText("Corte"));
  fireEvent.click(screen.getByText("Selecionar"));
  const name = screen.getByLabelText("Seu nome");
  fireEvent.change(name, { target: { value: "Teste" } });
  fireEvent.change(screen.getByLabelText("WhatsApp"), { target: { value: "11999999999" } });
  const submit = screen.getByText("Confirmar agendamento");
  for (let attempt = 1; attempt <= 3; attempt++) {
    if (attempt === 3) fireEvent.change(name, { target: { value: "Outro nome" } });
    fireEvent.click(submit);
    await waitFor(() => expect(createBooking).toHaveBeenCalledTimes(attempt));
    await screen.findByRole("alert");
  }
  const keys = createBooking.mock.calls.map(([, key]) => key);
  expect(keys[0]).toMatch(/^[a-f0-9-]{36}$/);
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[0]);
});
