export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

let binding = '';

export function bindAccount(value: string) {
  binding = value;
}

export function screenshotUrl(path: string) {
  return '/api' + path + (binding ? '?career_account=' + encodeURIComponent(binding) : '');
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (binding) headers.set('X-Career-Account', binding);
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api${path}`, { ...init, headers, cache: 'no-store' });
  if (!response.ok) {
    if (binding && (response.status === 401 || response.status === 409 && path === '/account/logout')) {
      window.location.reload();
    }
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
