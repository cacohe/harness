import { clearBrowserSession } from "../auth/browserSession";
import type { BrowserSession } from "./schema";

const MAX_JSON_CHARS = 1_048_576;

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export class ApiClient {
  constructor(
    private readonly session: BrowserSession,
    private readonly fetcher: typeof fetch = fetch,
  ) {}

  async request<T>(method: string, path: string, options: RequestInit = {}): Promise<T> {
    if (!path.startsWith("/v1/")) throw new Error("invalid API path");
    const headers = new Headers(options.headers);
    headers.set("Authorization", `Bearer ${this.session.token}`);
    headers.set("Accept", "application/json");
    const response = await this.fetcher(path, {
      ...options,
      method,
      headers,
      cache: "no-store",
    });
    if (response.status === 401) clearBrowserSession();
    const text = response.status === 204 ? "" : await response.text();
    if (text.length > MAX_JSON_CHARS) throw new ApiError("response_limit", "Response is too large.", 0);
    let payload: unknown = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        throw new ApiError("protocol_error", "The local service returned invalid JSON.", 0);
      }
    }
    if (!response.ok) {
      const error = payload as { error?: { code?: unknown; message?: unknown } };
      const code = error?.error?.code;
      const message = error?.error?.message;
      if (typeof code !== "string" || typeof message !== "string") {
        throw new ApiError("protocol_error", "The local service returned invalid data.", 0);
      }
      throw new ApiError(code, message, response.status);
    }
    return payload as T;
  }
}
