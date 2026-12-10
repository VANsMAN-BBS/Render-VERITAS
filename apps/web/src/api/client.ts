import type { ApiErrorPayload, SessionResponse } from "./types";

let session: SessionResponse | null = null;
let sessionPromise: Promise<SessionResponse> | null = null;

export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;

  constructor(status: number, payload: ApiErrorPayload | null) {
    const error = payload?.error ?? payload ?? {};
    super(error.message || `Request failed (${status})`);
    this.status = status;
    this.code = error.code || `HTTP_${status}`;
    this.details = error.details ?? {};
  }
}

export function clearSessionForTests(): void {
  session = null;
  sessionPromise = null;
}

export async function ensureSession(force = false): Promise<SessionResponse> {
  if (force) {
    session = null;
    sessionPromise = null;
  }
  if (session) return session;
  if (!sessionPromise) {
    sessionPromise = fetch("/api/session", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    }).then(async (response) => {
      if (!response.ok) {
        throw new ApiError(response.status, (await safeJson(response)) as ApiErrorPayload);
      }
      session = (await response.json()) as SessionResponse;
      return session;
    }).catch((error) => {
      sessionPromise = null;
      throw error;
    });
  }
  return sessionPromise;
}

async function safeJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function headersFor(method: string, sessionValue: SessionResponse, json: boolean): HeadersInit {
  const headers: Record<string, string> = {
    Accept: "application/json",
    "X-Translation-Audit-Token": sessionValue.token,
  };
  if (json) headers["Content-Type"] = "application/json";
  if (method.toUpperCase() !== "GET") {
    headers["X-Translation-Audit-CSRF"] = sessionValue.csrf_token;
  }
  return headers;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const current = await ensureSession();
  const method = (init.method || "GET").toUpperCase();
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: {
      ...headersFor(method, current, Boolean(init.body)),
      ...(init.headers || {}),
    },
  });
  if (!response.ok) {
    throw new ApiError(response.status, (await safeJson(response)) as ApiErrorPayload);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function upload<T>(path: string, form: FormData): Promise<T> {
  const current = await ensureSession();
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: headersFor("POST", current, false),
    body: form,
  });
  if (!response.ok) {
    throw new ApiError(response.status, (await safeJson(response)) as ApiErrorPayload);
  }
  return (await response.json()) as T;
}

export async function download(path: string, filename: string): Promise<void> {
  const current = await ensureSession();
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: {
      Accept: "*/*",
      "X-Translation-Audit-Token": current.token,
    },
  });
  if (!response.ok) {
    throw new ApiError(response.status, (await safeJson(response)) as ApiErrorPayload);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}
