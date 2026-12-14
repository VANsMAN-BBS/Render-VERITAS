import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { App } from "../App";
import { clearSessionForTests } from "../api/client";

function json(data: unknown): Response {
  return new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("application routing", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("routes the app shell to the Provider page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json({ token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" });
      if (url === "/api/health") return json({ status: "ok", version: "0.2", data_dir_writable: true, app_db_ready: true, report_dataset_configured: true, project_count: 0 });
      if (url === "/api/projects") return json([]);
      if (url === "/api/providers") return json([]);
      if (url === "/api/providers/presets") return json({ schema_version: "1.0.0", catalog_version: "2026.12.07", source_urls: [], presets: [{ preset_id: "OPENCODE_GO", name: "OpenCode Go", provider_kind: "OPENCODE_GO", description: "Go", base_url: "https://opencode.ai/inference/go/v1", default_protocol: "OPENAI_CHAT", protocols: ["OPENAI_CHAT"], model_discovery: true, editable_base_url: true, requires_api_key: true, docs_url: "https://opencode.ai/docs/console/go/", catalog_version: "2026.12.07", models: [], limitations: [] }] });
      return json({});
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={["/providers"]}>
            <App />
          </MemoryRouter>
        </QueryClientProvider>
      </I18nProvider>,
    );
    expect(await screen.findByText("Provider 预设")).toBeInTheDocument();
    expect(screen.getAllByText("OpenCode Go").length).toBeGreaterThan(0);
    expect(screen.getByText("0.1.0-beta.3")).toBeInTheDocument();
    expect(screen.queryByText("0.1.0-beta.2")).not.toBeInTheDocument();
  });
});
