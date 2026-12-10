function parseLaunchRequest(input) {
  if (typeof input !== "string" || input.length > 600) throw new Error("Invalid launch request");
  const parts = input.split("\n");
  if (parts.length !== 2 || !/^[A-Za-z0-9_-]{43}$/.test(parts[1])) {
    throw new Error("Invalid launch request");
  }
  const url = new URL(parts[0]);
  if (
    url.protocol !== "http:" ||
    url.hostname !== "127.0.0.1" ||
    !url.port ||
    url.username ||
    url.password ||
    url.pathname !== "/desktop" ||
    url.search ||
    !/^#bootstrap=[A-Za-z0-9_-]{43}$/.test(url.hash)
  ) throw new Error("Invalid launch request");
  return { url, nativeSecret: parts[1] };
}

module.exports = { parseLaunchRequest };
