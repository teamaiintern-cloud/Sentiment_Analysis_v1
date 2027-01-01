const TOKEN_KEY = "iw_access_token";
const LEGACY_TOKEN_KEY = "m13_access_token";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || localStorage.getItem(LEGACY_TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.removeItem(LEGACY_TOKEN_KEY);
  } else {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(LEGACY_TOKEN_KEY);
  }
}

async function parseBody(response: Response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { detail: text };
  }
}

function errorMessage(data: unknown, status: number) {
  if (data && typeof data === "object" && "detail" in data) {
    const detail = (data as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    return JSON.stringify(detail);
  }
  if (data && typeof data === "object" && "error_description" in data) {
    return String((data as { error_description: unknown }).error_description);
  }
  return `Request failed (${status})`;
}

export async function api<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {});
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(`/api${path}`, { ...options, headers });
  const data = await parseBody(response);
  if (!response.ok) {
    if (response.status === 401) {
      setToken(null);
      window.dispatchEvent(new Event("iw-session-expired"));
    }
    throw new ApiError(response.status, errorMessage(data, response.status));
  }
  return data as T;
}

export async function loadPublicConfig() {
  const response = await fetch("/api/v1/public-config");
  const data = await parseBody(response);
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(data, response.status));
  }
  return data as { supabase_url: string; supabase_publishable_key: string };
}

export async function supabaseAuth(path: string, body: Record<string, string>) {
  const config = await loadPublicConfig();
  const response = await fetch(`${config.supabase_url.replace(/\/$/, "")}${path}`, {
    method: "POST",
    headers: {
      apikey: config.supabase_publishable_key,
      Authorization: `Bearer ${config.supabase_publishable_key}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  const data = await parseBody(response);
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(data, response.status));
  }
  return data as { access_token?: string };
}

export function jsonBody(payload: unknown): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}
