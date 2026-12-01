import { exchangeBootstrap } from "./browserSession";

describe("exchangeBootstrap", () => {
  it("uses only the URL fragment and stores the browser token only for this tab", async () => {
    history.replaceState(null, "", "/?bootstrap=query-secret#bootstrap=fragment-secret");
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({ token: "browser-token", expires_at: "2026-12-01T12:00:00+00:00" }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const session = await exchangeBootstrap(location.hash, fetcher);

    expect(session).toEqual({ token: "browser-token", expiresAt: "2026-12-01T12:00:00+00:00" });
    const [url, init] = fetcher.mock.calls[0];
    expect(url).toBe("/v1/browser-sessions/exchange");
    expect(String(init?.body)).toBe('{"grant":"fragment-secret"}');
    expect(String(init?.body)).not.toContain("query-secret");
    expect(location.hash).toBe("");
    expect(sessionStorage.length).toBe(1);
    expect(sessionStorage.getItem(sessionStorage.key(0)!)).toContain("browser-token");
    expect(localStorage.length).toBe(0);
  });

  it("rejects malformed or expanded exchange responses", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({ token: "browser-token", expires_at: "not-a-date", unexpected: true }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(exchangeBootstrap("#bootstrap=grant", fetcher)).rejects.toThrow(
      "invalid browser session",
    );
    expect(sessionStorage.length).toBe(0);
  });

  it("stops reading an oversized exchange response", async () => {
    const huge = JSON.stringify({ token: "x".repeat(1_100_000), expires_at: "2099-01-01T00:00:00Z" });
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(huge, { status: 200, headers: { "Content-Type": "application/json" } }),
    );

    await expect(exchangeBootstrap("#bootstrap=grant", fetcher)).rejects.toThrow("too large");
    expect(sessionStorage.length).toBe(0);
  });
});
