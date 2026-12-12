export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
  }
}

function getErrorMessage(payload: unknown, status: number): string {
  if (typeof payload === 'object' && payload !== null) {
    const record = payload as Record<string, unknown>;
    if (typeof record.detail === 'string') return record.detail;
    if (typeof record.error === 'string') return record.error;
    if (typeof record.message === 'string') return record.message;
  }

  return `請求失敗（HTTP ${status}）`;
}

export async function apiFetch<T>(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(input, init);
  let payload: unknown;

  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  const isFailurePayload =
    typeof payload === 'object' &&
    payload !== null &&
    ((payload as Record<string, unknown>).success === false ||
      typeof (payload as Record<string, unknown>).error === 'string');

  if (!response.ok || isFailurePayload) {
    throw new ApiError(getErrorMessage(payload, response.status), response.status, payload);
  }

  return payload as T;
}

/**
 * Authorization header with a fresh Supabase access token.
 * Tokens expire about every hour; long loops (batch import) must call this per request
 * instead of reusing the token they started with. forceRefresh asks Supabase for a new one.
 */
export async function freshAuthHeader(forceRefresh = false): Promise<Record<string, string>> {
  const { supabase } = await import('../supabase');
  const { data } = forceRefresh
    ? await supabase.auth.refreshSession()
    : await supabase.auth.getSession();
  const token = data.session?.access_token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}
