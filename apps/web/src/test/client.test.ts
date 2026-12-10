import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, clearSessionForTests, ensureSession } from "../api/client";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client session and request headers", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("bootstraps token/csrf in memory and sends both on reads/writes", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/session") {
        return jsonResponse({ token: "local-token", csrf_token: "csrf-value", api_version: "0.2", origin_protection: "loopback" });
      }
      return jsonResponse({ ok: true, method: init?.method || "GET" });
    });
    vi.stubGlobal("fetch", fetchMock);

    await ensureSession();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    await api("/api/projects");
    const getInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect((getInit.headers as Record<string, string>)["X-Translation-Audit-Token"]).toBe("local-token");
    expect((getInit.headers as Record<string, string>)["X-Translation-Audit-CSRF"]).toBeUndefined();

    await api("/api/projects", { method: "POST", body: "{}" });
    const postInit = fetchMock.mock.calls[2][1] as RequestInit;
    expect((postInit.headers as Record<string, string>)["X-Translation-Audit-CSRF"]).toBe("csrf-value");
  });

  it("surfaces the backend error envelope without secrets", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/session") {
        return jsonResponse({ token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" });
      }
      return jsonResponse({ error: { code: "PROVIDER_AUTHENTICATION_FAILED", message: "bad key" } }, 401);
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(api("/api/providers/1/test", { method: "POST", body: "{}" })).rejects.toMatchObject({
      status: 401,
      code: "PROVIDER_AUTHENTICATION_FAILED",
    });
  });
});
