/** Typed fetch client for the FIDLEADS API with token refresh. */

const BASE = "/api/v1";
const ACCESS_KEY = "fidleads_access";
const REFRESH_KEY = "fidleads_refresh";

export class ApiError extends Error {
  code: string;
  status: number;
  constructor(message: string, status: number, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export const tokens = {
  get access() {
    return localStorage.getItem(ACCESS_KEY);
  },
  get refresh() {
    return localStorage.getItem(REFRESH_KEY);
  },
  set(access: string, refresh: string) {
    localStorage.setItem(ACCESS_KEY, access);
    localStorage.setItem(REFRESH_KEY, refresh);
  },
  clear() {
    localStorage.removeItem(ACCESS_KEY);
    localStorage.removeItem(REFRESH_KEY);
  },
};

let refreshPromise: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  if (!tokens.refresh) return false;
  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${BASE}/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: tokens.refresh }),
        });
        if (!res.ok) return false;
        const data = await res.json();
        tokens.set(data.access_token, data.refresh_token);
        return true;
      } catch {
        return false;
      } finally {
        refreshPromise = null;
      }
    })();
  }
  return refreshPromise;
}

interface RequestOptions extends RequestInit {
  auth?: boolean;
  formData?: FormData;
}

export async function api<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { auth = true, formData, headers, ...rest } = opts;

  const doFetch = () =>
    fetch(`${BASE}${path}`, {
      ...rest,
      headers: {
        ...(auth && tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {}),
        ...(formData ? {} : { "Content-Type": "application/json" }),
        ...(headers || {}),
      },
      body: formData ?? (rest.body as BodyInit | undefined),
    });

  let res = await doFetch();

  if (res.status === 401 && auth) {
    const refreshed = await tryRefresh();
    if (refreshed) {
      res = await doFetch();
    } else {
      tokens.clear();
    }
  }

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    let code = "error";
    try {
      const body = await res.json();
      if (body?.error?.message) {
        message = body.error.message;
        code = body.error.code || code;
      } else if (body?.detail) {
        message =
          typeof body.detail === "string"
            ? body.detail
            : body.detail.map((d: { msg?: string }) => d.msg).join(", ");
      }
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(message, res.status, code);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Download a job output file (CSV / JSON / XLSX). */
export async function downloadFile(path: string, filename: string): Promise<void> {
  const res = await fetch(`${BASE}${path}`, {
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
  });
  if (!res.ok) {
    let message = "Download failed.";
    try {
      const body = await res.json();
      message = body?.error?.message || message;
    } catch {
      /* ignore */
    }
    throw new ApiError(message, res.status);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
