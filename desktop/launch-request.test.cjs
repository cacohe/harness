const test = require("node:test");
const assert = require("node:assert/strict");
const { parseLaunchRequest } = require("./launch-request.cjs");

test("keeps the native project secret outside the renderer URL", () => {
  const grant = "a".repeat(43);
  const secret = "b".repeat(43);
  const { url, nativeSecret } = parseLaunchRequest(`http://127.0.0.1:8765/desktop#bootstrap=${grant}\n${secret}`);
  assert.equal(url.href, `http://127.0.0.1:8765/desktop#bootstrap=${grant}`);
  assert.equal(nativeSecret, secret);
  assert.equal(url.href.includes(secret), false);
});

test("rejects missing or appended launch secrets", () => {
  const address = `http://127.0.0.1:8765/desktop#bootstrap=${"a".repeat(43)}`;
  assert.throws(() => parseLaunchRequest(address));
  assert.throws(() => parseLaunchRequest(`${address}\n${"b".repeat(43)}\nextra`));
});
