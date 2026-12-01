import { decodeBrowserSession, decodeStoredBrowserSession, type BrowserSession } from "../api/schema";
import { readBoundedJson } from "../api/json";

export const BROWSER_SESSION_KEY = "harness.browser-session";

function bootstrapGrant(fragment: string): string {
  const params = new URLSearchParams(fragment.startsWith("#") ? fragment.slice(1) : "");
  const grants = params.getAll("bootstrap");
  if ([...params.keys()].some((key) => key !== "bootstrap") || grants.length !== 1) {
    throw new Error("invalid browser bootstrap");
  }
  const grant = grants[0];
  if (!grant || grant.length > 512) {
    throw new Error("invalid browser bootstrap");
  }
  return grant;
}

export async function exchangeBootstrap(
  fragment: string,
  fetcher: typeof fetch = fetch,
): Promise<BrowserSession> {
  const grant = bootstrapGrant(fragment);
  history.replaceState(history.state, "", `${location.pathname}${location.search}`);
  const response = await fetcher("/v1/browser-sessions/exchange", {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ grant }),
  });
  if (!response.ok) {
    throw new Error("browser session exchange failed");
  }
  const session = decodeBrowserSession(await readBoundedJson(response));
  sessionStorage.setItem(BROWSER_SESSION_KEY, JSON.stringify(session));
  return session;
}

export function loadBrowserSession(): BrowserSession | null {
  const stored = sessionStorage.getItem(BROWSER_SESSION_KEY);
  if (stored === null) return null;
  try {
    const session = decodeStoredBrowserSession(JSON.parse(stored));
    if (Date.parse(session.expiresAt) <= Date.now()) throw new Error("expired");
    return session;
  } catch {
    clearBrowserSession();
    return null;
  }
}

export function clearBrowserSession(): void {
  sessionStorage.removeItem(BROWSER_SESSION_KEY);
}
