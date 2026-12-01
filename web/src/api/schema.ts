export type BrowserSession = {
  token: string;
  expiresAt: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function decodeBrowserSession(value: unknown): BrowserSession {
  if (!isRecord(value) || Object.keys(value).sort().join(",") !== "expires_at,token") {
    throw new Error("invalid browser session");
  }
  const { token, expires_at: expiresAt } = value;
  if (
    typeof token !== "string" ||
    token.length === 0 ||
    token.length > 1024 ||
    typeof expiresAt !== "string" ||
    !Number.isFinite(Date.parse(expiresAt))
  ) {
    throw new Error("invalid browser session");
  }
  return { token, expiresAt };
}

export function decodeStoredBrowserSession(value: unknown): BrowserSession {
  if (!isRecord(value) || Object.keys(value).sort().join(",") !== "expiresAt,token") {
    throw new Error("invalid browser session");
  }
  const { token, expiresAt } = value;
  if (
    typeof token !== "string" ||
    token.length === 0 ||
    token.length > 1024 ||
    typeof expiresAt !== "string" ||
    !Number.isFinite(Date.parse(expiresAt))
  ) {
    throw new Error("invalid browser session");
  }
  return { token, expiresAt };
}
