// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { api } from "../src/api/client";
import { SessionContext } from "../src/auth/session-context";
import { PhoneAccess } from "../src/auth/PhoneAccess";
import { CustomerPage } from "../src/pages/CustomerPage";

vi.mock("../src/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  ensureCsrfCookie: vi.fn(),
  errorCode: () => undefined,
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const refresh = vi.fn();
const session = { status: "ready", user: { id: 1, role: "client" }, refresh };

test("antes de reservar, pede o código com telefone normalizado e atualiza a sessão", async () => {
  api.POST.mockResolvedValueOnce({ data: { challenge: "demo" } })
    .mockResolvedValueOnce({ data: session.user });
  render(<SessionContext value={{ refresh }}><PhoneAccess booking /></SessionContext>);
  fireEvent.change(screen.getByLabelText("Seu nome"), { target: { value: "Ryu" } });
  fireEvent.change(screen.getByLabelText("WhatsApp"), { target: { value: "(11) 99999-9999" } });
  fireEvent.click(screen.getByText("Receber código"));
  const input = await screen.findByLabelText("Código de 6 dígitos");
  expect(api.POST.mock.calls[0][1].body).toEqual({ phone: "+5511999999999", purpose: "first_booking" });
  expect(screen.getByText(/Reenviar em/).disabled).toBe(true);
  expect(refresh).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "012345" } });
  fireEvent.click(screen.getByText("Verificar código"));
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  expect(api.POST.mock.calls[1][1].body).toMatchObject({ challenge: "demo", code: "012345" });
});

function dashboard() {
  api.GET.mockImplementation(async (url) => {
    if (url.endsWith("reminders")) return { data: { enabled: false, available: true } };
    return { data: { results: [{
      id: 7, start: "2027-01-04T10:00:00-03:00", timezone: "America/Sao_Paulo",
      status: "confirmed", professional_label: "Ken", service_label: "Corte",
    }] } };
  });
  render(<MemoryRouter><SessionContext value={session}><CustomerPage /></SessionContext></MemoryRouter>);
}

test("histórico não confunde horário passado com atendimento e oculta ações", async () => {
  dashboard();
  await screen.findByText("Remarcar");
  fireEvent.click(screen.getByText("Histórico"));
  await screen.findByText("Horário passado");
  expect(screen.queryByText("Atendido")).toBeNull();
  expect(screen.queryByText("Cancelar horário")).toBeNull();
  expect(api.POST).not.toHaveBeenCalled();
});

test("consentimento é opcional e o reenvio exige confirmação sem expor o destino na chamada", async () => {
  dashboard();
  api.POST.mockResolvedValueOnce({ data: { enabled: true, available: true } })
    .mockResolvedValueOnce({ data: { state: "pending" } });
  const option = await screen.findByRole("checkbox");
  expect(option.checked).toBe(false);
  fireEvent.click(option);
  await waitFor(() => expect(api.POST).toHaveBeenCalledWith("/api/v1/me/reminders", { body: { enabled: true } }));
  fireEvent.click(await screen.findByText("Receber link pelo WhatsApp"));
  expect(api.POST).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Enviar link"));
  await screen.findByText(/Pedido de envio registrado/);
  const [path, args] = api.POST.mock.calls[1];
  expect(path).toBe("/api/v1/bookings/me/{id}/send-link");
  expect(args.params.path.id).toBe(7);
  expect(args.params.header["Idempotency-Key"]).toMatch(/^[a-f0-9-]{36}$/);
  expect(args.body).toBeUndefined();
});

test.each(["failed", "expired", "revoked", "unknown"])("reenvio com estado %s", async (state) => {
  dashboard();
  api.POST.mockRejectedValueOnce(new Error("timeout")).mockResolvedValueOnce({ data: { state } });
  fireEvent.click(await screen.findByText("Receber link pelo WhatsApp"));
  fireEvent.click(screen.getByText("Enviar link"));
  await screen.findByRole("alert");
  fireEvent.click(screen.getByText("Enviar link"));
  const uncertain = state === "unknown";
  await screen.findByText(uncertain ? /Envio sem confirmação/ : /O link não foi enviado/);
  const key = (i) => api.POST.mock.calls[i][1].params.header["Idempotency-Key"];
  expect(key(0)).toBe(key(1));
  const retry = screen.queryByText("Receber link pelo WhatsApp");
  if (uncertain) expect(retry).toBeNull();
  else {
    api.POST.mockResolvedValueOnce({ data: { state: "pending" } });
    fireEvent.click(retry);
    fireEvent.click(screen.getByText("Enviar link"));
    await screen.findByText(/Pedido de envio registrado/);
    expect(key(2)).not.toBe(key(1));
  }
});

test("preserva os dados enquanto o código é solicitado", async () => {
  api.POST.mockReturnValue(new Promise(() => {}));
  render(<SessionContext value={{ refresh }}><PhoneAccess booking /></SessionContext>);
  const name = screen.getByLabelText("Seu nome");
  const phone = screen.getByLabelText("WhatsApp");
  fireEvent.change(name, { target: { value: "Ryu" } });
  fireEvent.change(phone, { target: { value: "11999999999" } });
  fireEvent.click(screen.getByText("Receber código"));
  expect(name.disabled && phone.disabled).toBe(true);
});

test.each([[900, "15 minutos"], [60, "1 minuto"], [null, "mais tarde"]])(
  "informa a espera sinalizada pela API (%s)", async (seconds, expected) => {
    api.POST.mockResolvedValue({ response: { status: 429, headers: { get: () => seconds } } });
    render(<SessionContext value={{ refresh }}><PhoneAccess /></SessionContext>);
    fireEvent.change(screen.getByLabelText("WhatsApp"), { target: { value: "11999999999" } });
    fireEvent.click(screen.getByText("Receber código"));
    expect((await screen.findByRole("alert")).textContent).toContain(expected);
  },
);
