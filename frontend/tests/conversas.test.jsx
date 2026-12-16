// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, render, screen, fireEvent } from "@testing-library/react";
import { api } from "../src/api/client";
import { Conversas } from "../src/painel/Conversas";

vi.mock("../src/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() }, ensureCsrfCookie: vi.fn(), errorCode: () => undefined,
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function list(paused, assigned_to, revision) {
  return { data: { count: 1, results: [{
    id: 12, sender: "+5511999990001", paused, assigned_to, revision,
    recent: [{ message: "Quero falar com o barbeiro", created_at: "2027-01-01T10:00:00Z" }],
  }] } };
}

test("equipe assume e devolve com a revisão atual", async () => {
  api.GET.mockResolvedValueOnce(list("customer", null, 2))
    .mockResolvedValueOnce(list("staff", 7, 3)).mockResolvedValueOnce(list("", null, 4));
  api.POST.mockResolvedValue({ response: { ok: true } });
  render(<Conversas userId={7} />);
  fireEvent.click(await screen.findByText("Assumir conversa"));
  await screen.findByText("Com você");
  fireEvent.click(screen.getByText("Devolver ao agente"));
  await screen.findByText("Agente ativo");
  expect(api.POST.mock.calls.map(([, args]) => args.body)).toEqual([
    { action: "take", revision: 2 }, { action: "resume", revision: 3 },
  ]);
});

test("falha na tomada mantém o atendimento anterior", async () => {
  api.GET.mockResolvedValue(list("customer", null, 2));
  api.POST.mockRejectedValue(new Error("offline"));
  render(<Conversas userId={9} />);
  fireEvent.click(await screen.findByText("Assumir conversa"));
  await screen.findByRole("alert");
  expect(screen.queryByText("Com você")).toBeNull();
});
