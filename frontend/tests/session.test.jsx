// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import { api, ensureCsrfCookie } from "../src/api/client";
import { useSession } from "../src/auth/session-context";
import { SessionProvider } from "../src/auth/SessionProvider";

vi.mock("../src/api/client", () => ({
  api: { GET: vi.fn(), POST: vi.fn() },
  ensureCsrfCookie: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

test.each([200, 403, 503])("confere a sessão após logout recusado, /me %i", async (status) => {
  const { result } = renderHook(useSession, { wrapper: SessionProvider });
  api.GET.mockResolvedValueOnce({ data: { id: 9 } }).mockResolvedValueOnce({ response: { status } });
  api.POST.mockResolvedValueOnce({ response: { status: 403 } });
  await act(() => result.current.refresh());
  let error;
  await act(async () => { error = await result.current.logout(); });
  expect(ensureCsrfCookie).toHaveBeenCalledOnce();
  expect(result.current.user).toEqual(status === 403 ? null : { id: 9 });
  expect(Boolean(error)).toBe(status !== 403);
});
