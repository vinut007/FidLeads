// FIDLEADS Worker — serves the React build and reverse-proxies /api to the
// backend, so the whole app lives on one origin (api.ts uses relative paths,
// so no CORS and no hardcoded hosts anywhere in the frontend).
export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/api" || url.pathname.startsWith("/api/")) {
      const backend = new URL(env.BACKEND_URL);
      url.protocol = backend.protocol;
      url.host = backend.host;

      const headers = new Headers(request.headers);
      headers.delete("host");
      // Server-to-server hop: never forward the browser's Origin, so the
      // backend only ever sees same-origin requests (and CORS stays inert).
      headers.delete("origin");

      const init = { method: request.method, headers };
      if (request.method !== "GET" && request.method !== "HEAD") {
        // Stream the body straight through (50 MB uploads must not be
        // buffered — Workers only have 128 MB of memory).
        init.body = request.body;
      }
      return fetch(url, init);
    }

    // Everything else: static assets, with SPA fallback to index.html.
    return env.ASSETS.fetch(request);
  },
};
