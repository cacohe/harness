export type DesktopSession = {
  token: string;
  expiresAt: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function decodeDesktopSession(value: unknown): DesktopSession {
  if (!isRecord(value) || Object.keys(value).sort().join(",") !== "expires_at,token") {
    throw new Error("invalid desktop session");
  }
  const { token, expires_at: expiresAt } = value;
  if (
    typeof token !== "string" ||
    token.length === 0 ||
    token.length > 1024 ||
    typeof expiresAt !== "string" ||
    !Number.isFinite(Date.parse(expiresAt))
  ) {
    throw new Error("invalid desktop session");
  }
  return { token, expiresAt };
}

export function decodeStoredDesktopSession(value: unknown): DesktopSession {
  if (!isRecord(value) || Object.keys(value).sort().join(",") !== "expiresAt,token") {
    throw new Error("invalid desktop session");
  }
  const { token, expiresAt } = value;
  if (
    typeof token !== "string" ||
    token.length === 0 ||
    token.length > 1024 ||
    typeof expiresAt !== "string" ||
    !Number.isFinite(Date.parse(expiresAt))
  ) {
    throw new Error("invalid desktop session");
  }
  return { token, expiresAt };
}
