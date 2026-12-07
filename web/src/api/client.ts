import { clearBrowserSession } from "../auth/browserSession";
import { readBoundedJson } from "./json";
import type { BrowserSession } from "./schema";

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
    private readonly onUnauthorized?: () => void,
  ) {}

  async request<T>(method: string, path: string, options: RequestInit = {}): Promise<T> {
    const response = await this.fetchResponse(method, path, options);
    let payload: unknown = null;
    if (response.status !== 204) {
      try {
        payload = await readBoundedJson(response);
      } catch (error) {
        const message = error instanceof Error ? error.message : "The local service returned invalid JSON.";
        const code = message.includes("too large") ? "response_limit" : "protocol_error";
        throw new ApiError(code, message, 0);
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

  async fetchResponse(method: string, path: string, options: RequestInit = {}): Promise<Response> {
    if (!path.startsWith("/v1/")) throw new Error("invalid API path");
    const headers = new Headers(options.headers);
    headers.set("Authorization", `Bearer ${this.session.token}`);
    headers.set("Accept", "application/json");
    const fetcher = this.fetcher;
    const response = await fetcher(path, {
      ...options,
      method,
      headers,
      cache: "no-store",
    });
    if (response.status === 401) {
      clearBrowserSession();
      this.onUnauthorized?.();
    }
    return response;
  }

  async requestDecoded<T>(
    method: string,
    path: string,
    decode: (value: unknown) => T,
    options: RequestInit = {},
  ): Promise<T> {
    return decode(await this.request<unknown>(method, path, options));
  }
}
