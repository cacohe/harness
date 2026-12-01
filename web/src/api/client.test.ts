import { ApiClient } from "./client";

describe("ApiClient", () => {
  it("calls browser fetchers without rebinding their receiver", async () => {
    const fetcher = function (this: unknown): Promise<Response> {
      if (this !== undefined) throw new TypeError("Illegal invocation");
      return Promise.resolve(
        new Response(JSON.stringify({ sessions: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    } as typeof fetch;
    const client = new ApiClient(
      { token: "browser-token", expiresAt: "2099-01-01T00:00:00Z" },
      fetcher,
    );

    await expect(client.request("GET", "/v1/sessions?limit=1")).resolves.toEqual({ sessions: [] });
  });
});
