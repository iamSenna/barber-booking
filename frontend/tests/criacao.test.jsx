// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { createBooking } from "../src/booking/api";
import { SessionContext } from "../src/auth/session-context";
import { BookingPage } from "../src/pages/BookingPage";

let verify = false;
afterEach(() => {
  verify = false;
  cleanup();
  vi.resetAllMocks();
});

vi.mock("../src/tenant/tenant-context", () => ({
  useTenant: () => ({
    status: "tenant",
    tenant: { customer_verification: verify, timezone: "America/Sao_Paulo", booking_horizon_days: 30 },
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
  render(<MemoryRouter><SessionContext value={{ user: null }}><BookingPage /></SessionContext></MemoryRouter>);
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

test.each([
  [true, "após sucesso"], [true, "durante o envio"], [true, "troca de conta"],
  [false, "após sucesso"], [false, "durante o envio"],
])(
  "verificação %s descarta o link ao sair ou trocar de conta (%s)", async (enabled, when) => {
    verify = enabled;
    const user = { id: 1, role: verify ? "client" : "professional", name: "Ryu", phone: "+5511999990001" };
    const view = (who) => (
      <MemoryRouter>
        <SessionContext value={{ user: who, status: "ready", refresh: vi.fn() }}>
          <BookingPage />
        </SessionContext>
      </MemoryRouter>
    );
    let finish;
    createBooking.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const { rerender } = render(view(verify ? null : user));
    fireEvent.click(await screen.findByText("Corte"));
    fireEvent.click(screen.getByText("Selecionar"));
    if (verify) {
      expect(screen.getByText("Confirme seu WhatsApp")).toBeTruthy();
      rerender(view(user));
    } else {
      fireEvent.change(screen.getByLabelText("Seu nome"), { target: { value: "Teste" } });
      fireEvent.change(screen.getByLabelText("WhatsApp"), { target: { value: "11999999999" } });
    }
    fireEvent.click(screen.getByText("Confirmar agendamento"));
    if (when === "durante o envio") rerender(view(null));
    await act(async () => finish({
      kind: "created", booking: { professional: 2, start: "2027-01-04T10:00:00-03:00", token: "demo" },
    }));
    if (when !== "durante o envio") {
      expect(screen.getByText("Copiar link")).toBeTruthy();
      rerender(view(when === "troca de conta" ? { ...user, id: 2 } : null));
    }
    expect(screen.queryByText("Copiar link")).toBeNull();
    expect(screen.queryByText(/\/r\/demo/)).toBeNull();
    rerender(view(user));
    expect(screen.queryByText("Ver meu horário")).toBeNull();
  },
);
