import { decodeDesktopSession, decodeStoredDesktopSession, type DesktopSession } from "../api/schema";
import { readBoundedJson } from "../api/json";

export const DESKTOP_SESSION_KEY = "harness.desktop-session";

function bootstrapGrant(fragment: string): string {
  const params = new URLSearchParams(fragment.startsWith("#") ? fragment.slice(1) : "");
  const grants = params.getAll("bootstrap");
  if ([...params.keys()].some((key) => key !== "bootstrap") || grants.length !== 1) {
    throw new Error("invalid desktop bootstrap");
  }
  const grant = grants[0];
  if (!grant || grant.length > 512) {
    throw new Error("invalid desktop bootstrap");
  }
  return grant;
}

export async function exchangeBootstrap(
  fragment: string,
  fetcher: typeof fetch = fetch,
): Promise<DesktopSession> {
  const grant = bootstrapGrant(fragment);
  history.replaceState(history.state, "", `${location.pathname}${location.search}`);
  const response = await fetcher("/v1/desktop-sessions/exchange", {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ grant }),
  });
  if (!response.ok) {
    throw new Error("desktop session exchange failed");
  }
  const session = decodeDesktopSession(await readBoundedJson(response));
  sessionStorage.setItem(DESKTOP_SESSION_KEY, JSON.stringify(session));
  return session;
}

export function loadDesktopSession(): DesktopSession | null {
  const stored = sessionStorage.getItem(DESKTOP_SESSION_KEY);
  if (stored === null) return null;
  try {
    const session = decodeStoredDesktopSession(JSON.parse(stored));
    if (Date.parse(session.expiresAt) <= Date.now()) throw new Error("expired");
    return session;
  } catch {
    clearDesktopSession();
    return null;
  }
}

export function clearDesktopSession(): void {
  sessionStorage.removeItem(DESKTOP_SESSION_KEY);
}
