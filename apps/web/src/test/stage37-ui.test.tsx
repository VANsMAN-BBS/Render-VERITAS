import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "../i18n";
import { PRODUCT_VERSION } from "../version";
import { CONCURRENCY_OPTIONS, DEFAULT_CONCURRENCY, MAX_CONCURRENCY } from "../concurrency";
import { ReviewPage } from "../pages/Review";
import { SettingsPage } from "../pages/Settings";
import { clearSessionForTests } from "../api/client";

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function renderWithProviders(element: ReactNode, route = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>{element}</MemoryRouter>
      </QueryClientProvider>
    </I18nProvider>,
  );
}

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

const session = { token: "t", csrf_token: "c", api_version: "0.2", origin_protection: "loopback" };

describe("Stage 37 UI", () => {
  beforeEach(() => {
    clearSessionForTests();
    vi.restoreAllMocks();
  });

  it("centralizes the beta.4 product version and displays it in Settings", async () => {
    expect(PRODUCT_VERSION).toBe("0.1.0-beta.4");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/health") {
        return json({
          status: "ok",
          version: "0.2.0",
          product_version: "0.1.0-beta.4",
          data_dir_writable: true,
          app_db_ready: true,
          report_dataset_configured: true,
          project_count: 0,
        });
      }
      return json({});
    }));
    renderWithProviders(<SettingsPage />, "/settings");
    expect(await screen.findByText("0.1.0-beta.4")).toBeInTheDocument();
    expect(screen.queryByText("0.1.0-beta.3")).not.toBeInTheDocument();
  });

  it("offers audit concurrency 1-8 with default 4 and submits the selected value", async () => {
    expect(DEFAULT_CONCURRENCY).toBe(4);
    expect(MAX_CONCURRENCY).toBe(8);
    expect([...CONCURRENCY_OPTIONS]).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    let createBody: Record<string, unknown> | null = null;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/session") return json(session);
      if (url === "/api/projects") {
        return json([{ project_id: "PRJ_1", name: "Project", status: "EXTRACTED", source_language: "en", target_language: "zh-CN", created_at: "2026-12-09T00:00:00Z", updated_at: "2026-12-09T00:00:00Z", last_used_at: "2026-12-09T00:00:00Z", files: [], extraction: {} }]);
      }
      if (url === "/api/providers") {
        return json([{ provider_id: "PRV_1", name: "Provider", provider_type: "OPENAI_COMPATIBLE", provider_kind: "OPENCODE_GO", protocol: "OPENAI_CHAT", base_url: "https://example.test", model: "model", temperature: 0.2, max_output_tokens: 4096, timeout_seconds: 180, enabled: true, has_api_key: true }]);
      }
      if (url === "/api/prompts") {
        return json([{ prompt_id: "translation_audit.chapter_audit", version: "1.3.0", name: "Audit" }]);
      }
      if (url.endsWith("/alignment/chapters")) {
        return json({ groups: [{ chapter_id: "CH001", source_chapter_ids: ["S_CH001"], target_chapter_ids: ["T_CH001"], relation: "ONE_TO_ONE" }] });
      }
      if (url.endsWith("/review-batches/estimate")) {
        return json({ chapter_count: 1, task_count: 1, estimated_input_tokens: 120 });
      }
      if (url.endsWith("/review-batches") && init?.method === "POST") {
        createBody = JSON.parse(String(init.body));
        return json({ batch_id: "BATCH_1" });
      }
      return json({});
    }));
    renderWithProviders(
      <Routes>
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/batches/:projectId/:batchId" element={<LocationProbe />} />
      </Routes>,
      "/review",
    );
    await screen.findByText(/可审校章节/);
    const select = screen.getByLabelText(/审校并发/) as HTMLSelectElement;
    expect(select.value).toBe("4");
    expect(Array.from(select.options).map((option) => option.value)).toEqual(["1", "2", "3", "4", "5", "6", "7", "8"]);
    expect(select.selectedOptions[0].textContent).toContain("默认");
    expect(screen.getByText("4 / 8")).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "8" } });
    expect(select.value).toBe("8");
    const createButton = screen.getByRole("button", { name: "创建审校任务" });
    await waitFor(() => expect(createButton).not.toBeDisabled());
    fireEvent.click(createButton);
    await waitFor(() => expect((createBody as Record<string, unknown> | null)?.concurrency).toBe(8));
    expect((createBody as Record<string, unknown> | null)?.provider_id).toBe("PRV_1");
  });
});
