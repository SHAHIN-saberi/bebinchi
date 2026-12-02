/**
 * The single HTTP seam (§16.10).
 *
 * Rules encoded here, not repeated in every component:
 *
 * - same-origin relative URLs only, so no CORS and no token to a third party;
 * - JSON in, JSON out, UTF-8 explicitly;
 * - every state-changing call carries `X-CSRFToken` (C-136/C-139);
 * - a 403 means "refresh the token and retry once", because the token can
 *   rotate in another tab;
 * - the two governed error shapes are `{detail}` and `{field: [msg]}`, and a
 *   caller gets both without parsing text.
 */
import { csrfHeaders, readCsrfToken } from "./csrf";

export interface FieldErrors {
  [field: string]: string[];
}

export class ApiFailure extends Error {
  readonly status: number;
  readonly detail: string | null;
  readonly fields: FieldErrors;

  constructor(status: number, detail: string | null, fields: FieldErrors = {}) {
    super(detail ?? `HTTP ${status}`);
    this.name = "ApiFailure";
    this.status = status;
    this.detail = detail;
    this.fields = fields;
  }

  /** First message for a field, for inline display next to an input. */
  fieldMessage(field: string): string | null {
    return this.fields[field]?.[0] ?? null;
  }
}

type Method = "GET" | "POST" | "PATCH" | "DELETE";

interface RequestOptions {
  method?: Method;
  body?: unknown;
  signal?: AbortSignal;
}

async function parseError(response: Response): Promise<ApiFailure> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (payload !== null && typeof payload === "object") {
    const record = payload as Record<string, unknown>;
    if (typeof record.detail === "string") {
      return new ApiFailure(response.status, record.detail);
    }
    const fields: FieldErrors = {};
    for (const [key, value] of Object.entries(record)) {
      if (key === "errors") continue;
      if (Array.isArray(value)) {
        fields[key] = value.map(String);
      } else if (typeof value === "string") {
        fields[key] = [value];
      }
    }
    return new ApiFailure(response.status, null, fields);
  }

  return new ApiFailure(response.status, null);
}

async function send(path: string, options: RequestOptions, retry: boolean): Promise<Response> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json; charset=utf-8";
  }
  if (method !== "GET") {
    Object.assign(headers, csrfHeaders());
  }

  const response = await fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    signal: options.signal,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });

  // A rotated token is a 403, not a lost session; retry once with the fresh
  // cookie rather than surfacing a scary error to the user.
  if (response.status === 403 && method !== "GET" && retry && readCsrfToken() !== null) {
    return send(path, options, false);
  }
  return response;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await send(path, options, true);
  if (!response.ok) {
    throw await parseError(response);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: "POST", body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: "PATCH", body }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
};

export async function uploadPhoto(file: File): Promise<void> {
  const form = new FormData();
  form.append("image", file);
  const response = await fetch("/api/auth/me/photo/", {
    method: "POST",
    credentials: "same-origin",
    headers: csrfHeaders(),
    body: form,
  });
  if (!response.ok) throw await parseError(response);
}
