export function resetCredentials(name: string, form: FormData) {
  const code = String(form.get('code') ?? '').replace(/\s/g, '');
  const password = String(form.get('password') ?? '');
  if (!/^\d{6,10}$/.test(code)) {
    return { error: 'Enter the numeric code from your email.', field: 'code' } as const;
  }
  if (Array.from(password).length < 12) {
    return { error: 'Use at least 12 characters for your new password.', field: 'password' } as const;
  }
  return { name, code, password };
}
