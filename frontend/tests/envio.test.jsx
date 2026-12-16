// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { BookingDetail } from "../src/painel/BookingDetail";
import { getLinkStatus, sendBookingLink } from "../src/painel/api";

vi.mock("../src/painel/api", () => ({
  getBookingWithToken: async () => ({ token: "sintetico" }),
  cancelBookingAsStaff: vi.fn(),
  sendBookingLink: vi.fn(),
  getLinkStatus: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function open() {
  render(<BookingDetail
    booking={{
      id: 7, status: "confirmed", customer: { name: "Ken", phone: "+5511999999999" },
      start: "2099-01-04T10:00:00-03:00", end: "2099-01-04T10:30:00-03:00",
    }}
    timeZone="America/Sao_Paulo" serviceName="Corte" professionalName="Ryu" tenantName="Ryu"
  />);
  fireEvent.click(screen.getByText("Reenviar link"));
}

test("canal desligado mantém a ação manual e não envia", async () => {
  getLinkStatus.mockResolvedValue({ enabled: false, state: null });
  open();
  expect(await screen.findByText("Enviar no WhatsApp")).toBeTruthy();
  expect(screen.queryByText("Enviar pela barbearia")).toBeNull();
  expect(sendBookingLink).not.toHaveBeenCalled();
});

test("perda de resposta mantém a chave e envio incerto impede repetir pelo canal", async () => {
  getLinkStatus.mockResolvedValue({ enabled: true, state: null });
  sendBookingLink.mockRejectedValueOnce(new Error("Sem resposta"))
    .mockResolvedValueOnce({ enabled: true, state: "unknown" });
  open();
  const submit = await screen.findByText("Enviar pela barbearia");
  expect(sendBookingLink).not.toHaveBeenCalled();
  fireEvent.click(submit);
  await screen.findByRole("alert");
  fireEvent.click(submit);
  await screen.findByText(/Envio incerto/);
  expect(sendBookingLink.mock.calls[0][1]).toMatch(/^[a-f0-9-]{36}$/);
  expect(sendBookingLink.mock.calls[0]).toEqual(sendBookingLink.mock.calls[1]);
  expect(screen.queryByText("Enviar pela barbearia")).toBeNull();
  expect(screen.queryByText("Enviar no WhatsApp")).toBeNull();
  getLinkStatus.mockResolvedValueOnce({ enabled: true, state: "delivered" });
  fireEvent.click(screen.getByText("Atualizar envio"));
  await screen.findByText("Mensagem entregue.");
});

test("a ficha identifica o canal e evita repetir o telefone de um cliente sem nome", () => {
  render(<BookingDetail
    booking={{
      id: 9, status: "confirmed", source: "whatsapp", customer: { name: "", phone: "+5511999999999" },
      start: "2099-01-04T10:00:00-03:00", end: "2099-01-04T10:30:00-03:00",
    }}
    timeZone="America/Sao_Paulo" serviceName="Corte" professionalName="Ryu" tenantName="Ryu"
  />);
  expect(screen.getByText("WhatsApp")).toBeTruthy();
  expect(screen.getAllByText("+5511999999999")).toHaveLength(1);
});
