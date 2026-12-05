// FIDLEADS Worker — serves the React build and reverse-proxies /api to the
// backend, so the whole app lives on one origin (api.ts uses relative paths,
// so no CORS and no hardcoded hosts anywhere in the frontend).
//
// It also exposes a narrow, authenticated LinkedIn guest-API proxy. Render's
// free tier shares egress IPs that LinkedIn rate-limits after one request;
// Cloudflare's egress is not blocked, so the backend uses this route to keep
// the LinkedIn Job Finder reliable. Only the two public guest endpoints are
// reachable, and only with the shared secret.

const LINKEDIN_HOSTS = [
  "www.linkedin.com",
  "uk.linkedin.com",
  "de.linkedin.com",
  "ca.linkedin.com",
  "au.linkedin.com",
  "fr.linkedin.com",
  "nl.linkedin.com",
  "sg.linkedin.com",
];

const LINKEDIN_HEADERS = {
  "user-agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
  accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
  "accept-language": "en-US,en;q=0.9",
  referer: "https://www.linkedin.com/jobs/search",
};

// Plain web-search relay. Render's free-tier egress IP gets a degraded
// Bing answer (the site: operator is silently ignored), so the backend
// retries refused/site-ignored queries from this neutral egress.
const SEARCH_HEADERS = {
  "user-agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
  accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
  "accept-language": "en-US,en;q=0.9",
  referer: "https://www.bing.com/",
};

function searchTarget(url) {
  const q = (url.searchParams.get("q") || "").trim().slice(0, 500);
  if (!q) return null;
  const target = new URL("https://www.bing.com/search");
  target.searchParams.set("q", q);
  target.searchParams.set("count", (url.searchParams.get("count") || "20").slice(0, 3));
  target.searchParams.set("setlang", "en");
  return target;
}

function linkedinTarget(url) {
  if (url.pathname === "/internal/linkedin/search") {
    const target = new URL(
      "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
    );
    for (const key of [
      "keywords",
      "location",
      "start",
      "trk",
      "f_TPR",
      "f_WT",
    ]) {
      const value = url.searchParams.get(key);
      if (value !== null) target.searchParams.set(key, value.slice(0, 500));
    }
    return target;
  }
  const match = url.pathname.match(/^\/internal\/linkedin\/job\/(\d{6,})$/);
  if (match) {
    return new URL(
      `https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/${match[1]}`,
    );
  }
  // Public posting page: heavier, but far less throttled than the guest
  // detail endpoint, and it carries the same description/salary/criteria.
  const view = url.pathname.match(/^\/internal\/linkedin\/view\/(\d{6,})$/);
  if (view) {
    return new URL(`https://www.linkedin.com/jobs/view/${view[1]}`);
  }
  return null;
}

function looksBlocked(body) {
  const head = body.slice(0, 4000).toLowerCase();
  if (head.includes('http-equiv="refresh"') && head.includes("linkedin.com")) {
    return true;
  }
  if (head.includes("authwall")) return true;
  if (head.includes("<html") && head.includes("<script")) {
    return !(
      body.includes("base-card") ||
      body.includes("top-card-layout") ||
      body.includes("description__text") ||
      body.includes("show-more-less-html")
    );
  }
  return false;
}

async function fetchLinkedIn(target) {
  for (const host of LINKEDIN_HOSTS) {
    const attempt = new URL(target.toString());
    attempt.host = host;
    let response;
    try {
      response = await fetch(attempt.toString(), {
        headers: LINKEDIN_HEADERS,
        redirect: "follow",
        signal: AbortSignal.timeout(8000),
      });
    } catch {
      continue;
    }
    if (response.status === 429 || response.status === 403 || response.status === 999) {
      continue;
    }
    if (!response.ok) continue;

    const body = await response.text();
    // A short empty body is a legitimate "no jobs" page; a JS/meta-refresh
    // challenge page is not. Never relay the challenge as empty results.
    if (looksBlocked(body)) continue;
    return new Response(body, {
      status: 200,
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "no-store",
        "x-fidleads-linkedin-host": host,
      },
    });
  }
  return new Response("LinkedIn guest endpoint rate-limited", {
    status: 429,
    headers: {
      "content-type": "text/plain; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}

async function fetchSearch(target) {
  let response;
  try {
    response = await fetch(target.toString(), {
      headers: SEARCH_HEADERS,
      redirect: "follow",
      signal: AbortSignal.timeout(10000),
    });
  } catch {
    return new Response("Search upstream fetch failed", {
      status: 502,
      headers: { "content-type": "text/plain", "cache-control": "no-store" },
    });
  }
  const body = await response.text();
  // Relay status + body unchanged: the backend owns the honesty rules
  // (challenge detection, empty-SERP detection, parse).
  return new Response(body, {
    status: response.status,
    headers: {
      "content-type": "text/html; charset=utf-8",
      "cache-control": "no-store",
      "x-fidleads-search": "bing",
    },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname.startsWith("/internal/")) {
      if (request.method !== "GET") {
        return new Response("Method not allowed", { status: 405 });
      }
      const expected = env.LINKEDIN_PROXY_SECRET || "";
      const supplied = request.headers.get("x-fidleads-proxy") || "";
      if (!expected || supplied !== expected) {
        return new Response("Not found", { status: 404 });
      }
      if (url.pathname === "/internal/search") {
        const target = searchTarget(url);
        if (!target) return new Response("Bad request", { status: 400 });
        return fetchSearch(target);
      }
      const target = linkedinTarget(url);
      if (!target) return new Response("Not found", { status: 404 });
      return fetchLinkedIn(target);
    }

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
