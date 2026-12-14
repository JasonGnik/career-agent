export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api${path}`, { ...init, headers, cache: 'no-store' });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = error?.detail;
    if (typeof detail === 'string') throw new ApiError(response.status, detail);
    const issue = Array.isArray(detail) ? detail[0] : null;
    if (Array.isArray(issue?.loc) && typeof issue.msg === 'string') {
      throw new ApiError(response.status, [issue.loc.filter((part: unknown) => part !== 'body').join(' · '), issue.msg].filter(Boolean).join(' — '));
    }
    throw new ApiError(response.status, `Local API request failed (${response.status}).`);
  }
  return response.json() as Promise<T>;
}
