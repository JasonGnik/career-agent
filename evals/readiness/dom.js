async () => {
  const all = selector => [...document.querySelectorAll(selector)]
  const visible = e => !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden'
  document.activeElement?.blur()
  const controls = () => all('input:not([type=hidden]),textarea,select,button,[role=button],[role=checkbox],[role=radio],[role=combobox],[contenteditable=true]')
  controls().filter(e => e.willValidate && !e.checkValidity())
  await new Promise(resolve => setTimeout(resolve, 350))
  const fields = await Promise.all(controls().map(async e => ({
    id: e.id, name: e.name, type: e.type, role: e.role,
    label: e.getAttribute('aria-label') || [...(e.labels || [])].map(l => l.innerText).join(' '),
    text: e.innerText?.slice(0, 500), visible: visible(e), connected: e.isConnected,
    required: e.required || e.getAttribute('aria-required') === 'true',
    disabled: e.matches(':disabled,[aria-disabled=true]') || !!e.closest('[inert]'),
    checked: e.getAttribute('aria-checked') ?? e.checked,
    value: e.matches('[type=password],[autocomplete=one-time-code],[maxlength="1"],[id^="pin-code-"],[id*="otp" i],[name*="verification" i],button') ? null : e.value,
    selected: e.selectedOptions && [...e.selectedOptions].map(o => o.text),
    invalid: e.willValidate && !e.validity.valid || e.getAttribute('aria-invalid') === 'true',
    message: e.validationMessage,
    files: await Promise.all([...(e.files || [])].map(async file => ({
      name: file.name, size: file.size,
      sha256: [...new Uint8Array(await crypto.subtle.digest('SHA-256', await file.arrayBuffer()))]
        .map(b => b.toString(16).padStart(2,'0')).join('')
    })))
  })))
  return {
    url: location.origin + location.pathname, text: document.body.innerText, fields,
    alerts: all('[role=alert],:invalid,[aria-invalid=true]').filter(visible).map(e => e.id || e.innerText),
    frames: all('iframe').map(e => ({title:e.title, visible:visible(e)})),
    captchaWidget: !!document.querySelector('[data-sitekey],iframe[src*=captcha],script[src*=captcha]')
  }
}
