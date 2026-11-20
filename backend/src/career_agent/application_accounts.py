"""Bounded employer account tool. Secrets only travel vault -> browser input.

No arbitrary credential lookups, plaintext fallback, account recovery, or CAPTCHA
solving. An unconfirmed registration is journaled and must not be replayed. The
caller holds the shared browser lease and provides an observed job-bound URL.
"""
import hashlib
import secrets
import string
import sys
from urllib.parse import urlsplit, parse_qs
from .store import now


class AccountUnavailable(RuntimeError):
    pass


class MacOSVault:
    def __init__(self):
        if sys.platform != 'darwin':
            raise AccountUnavailable('Configure an OS credential vault on this platform')
        from keyring.backends.macOS import Keyring
        self.backend = Keyring()  # Explicit backend: never a plaintext/null fallback.

    def get(self, reference):
        try:
            return self.backend.get_password('career-agent.employer-accounts', reference)
        except Exception:
            raise AccountUnavailable('Credential vault is unavailable or locked') from None

    def set(self, reference, password):
        try:
            self.backend.set_password('career-agent.employer-accounts', reference, password)
        except Exception:
            raise AccountUnavailable('Could not save employer credential in OS vault') from None


def account_reference(scope, employer_url, email):
    p = urlsplit(employer_url)
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise AccountUnavailable('Employer account requires a bound HTTPS destination')
    # Shared-host ATS accounts must be tenant scoped. Unknown platforms retain an
    # exact path rather than risk releasing a credential to another employer.
    from .application_platforms import platform_for
    platform = platform_for(employer_url)
    parts = [x for x in p.path.split('/') if x]
    tenant = p.path.rstrip('/')
    if platform in ('icims', 'workday'):
        tenant = p.hostname.lower()  # These employer tenants have distinct hosts.
    elif platform == 'adp':
        tenant = 'cid:' + parse_qs(p.query).get('cid', [tenant])[0]
    elif platform == 'paycom' and 'portal' in parts:
        i = parts.index('portal')
        if len(parts) > i + 1: tenant = 'portal:' + parts[i + 1]
    elif platform in ('ashby', 'greenhouse', 'rippling') and parts:
        tenant = parts[0]
    identity = '|'.join((scope, p.hostname.lower(), tenant, email.strip().lower()))
    return hashlib.sha256(identity.encode()).hexdigest()


def generate_password():
    alphabet = string.ascii_letters + string.digits + '!@#%-_'
    while True:
        password = ''.join(secrets.choice(alphabet) for _ in range(24))
        if all(any(c in group for c in password) for group in
               (string.ascii_lowercase, string.ascii_uppercase, string.digits, '!@#%-_')):
            return password


ACCOUNT_FORM = r'''() => {
 const visible=e=>!!e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
 const forms=[...document.querySelectorAll('form')].filter(f=>[...f.querySelectorAll('input[type=password]')].some(visible));
 if(forms.length!==1)return null;
 const f=forms[0], inputs=[...f.querySelectorAll('input')].filter(e=>visible(e)&&!e.disabled);
 const buttons=[...f.querySelectorAll('button,input[type=submit]')].filter(e=>visible(e)&&!e.disabled);
 const label=e=>(e.innerText||e.value||e.getAttribute('aria-label')||'').trim();
 const eligible=buttons.filter(e=>/^(create (?:an )?account|sign up|register|sign in|log in|login)$/i.test(label(e)));
 if(eligible.length!==1)return null;
 const button=eligible[0], create=/create|sign up|register/i.test(label(button));
 const emails=inputs.filter(e=>e.type==='email'||e.autocomplete==='username'||/^(email|username)$/i.test(e.name));
 const passwords=inputs.filter(e=>e.type==='password');
 const unsupported=[...f.querySelectorAll('input,select,textarea')].filter(e=>visible(e)&&!e.disabled&&e.required&&!emails.includes(e)&&!passwords.includes(e)&&!(e.type==='checkbox'?e.checked:e.value));
 if(emails.length!==1||!passwords.length||passwords.length>(create?2:1))return null;
 window.__careerAccountElements={form:f,email:emails[0],passwords,button};
 return {mode:create?'register':'login',missing:unsupported.map(e=>[...e.labels||[]].map(l=>l.innerText).join(' ')||e.name||'Required account field'),action:f.action};
}'''


def ensure_account(store, scope, run_id, page, *, employer_url, email, authorized=False, vault=None):
    """Execute one observed account form; return secret-free verified outcome.

    Same-host forms only. Cross-origin SSO and registration links need an explicit
    adapter/handoff. This never selects unchecked terms, marketing, or other consent.
    """
    result = {'tool': 'ensure_account', 'status': 'blocked', 'blocker_code': 'account_required'}
    if not authorized:
        return {**result, 'reason': 'Employer account handling is not authorized for this workflow'}
    if not email or '@' not in email:
        return {**result, 'reason': 'A user-controlled email is required'}
    ref = account_reference(scope, employer_url, email)
    origin = urlsplit(employer_url).hostname
    if urlsplit(page.url).hostname != origin or urlsplit(page.url).scheme != 'https':
        return {**result, 'reason': 'Account destination is not bound to this employer'}
    if account_reference(scope, page.url, email) != ref:
        return {**result, 'reason': 'Account page belongs to a different or unrecognized employer tenant'}
    form = page.evaluate(ACCOUNT_FORM)
    if not form:
        return {**result, 'reason': 'Account form needs a platform adapter or human handoff'}
    action = urlsplit(form['action'])
    if action.scheme != 'https' or action.hostname != origin or action.port not in (None,443) or action.username or action.password:
        return {**result, 'reason': 'Account form action is outside the bound employer'}
    from .application_platforms import platform_for
    if platform_for(employer_url) != 'custom' and account_reference(scope, form['action'], email) != ref:
        return {**result, 'reason': 'Account form action belongs to a different or unrecognized employer tenant'}
    if form['missing']:
        return {**result, 'reason': 'Additional required account fields or consent', 'missing_details': form['missing']}
    record = store.get(scope, 'employer_account', ref) or {}
    if form['mode'] == 'register' and record.get('registration_attempted'):
        return {**result, 'reason': 'Registration already attempted; use login or reconcile verification', 'credential_ref': ref}
    try:
        vault = vault or MacOSVault()
        password = vault.get(ref)
        if not password and form['mode'] == 'login':
            return {**result, 'reason': 'No saved credential for this employer; registration or user login needed'}
        if not password:
            password = generate_password()
            vault.set(ref, password)  # Persist before any external side effect.
        store.put(scope, 'employer_account', ref, {**record, 'credential_ref': ref,
                  'employer_host': origin, 'state': 'credential_saved', 'updated_at': now()})
        # Never return credentials or include them in trace arguments/exceptions.
        page.evaluate_handle('()=>window.__careerAccountElements.email').as_element().fill(email)
        handles = page.evaluate_handle('()=>window.__careerAccountElements.passwords').get_properties()
        for key, handle in handles.items():
            if key.isdigit(): handle.as_element().fill(password)
        valid = page.evaluate('()=>window.__careerAccountElements.form.checkValidity()')
        if not valid:
            return {**result, 'reason': 'Account fields did not pass browser validation', 'credential_ref': ref}
        record = store.get(scope, 'employer_account', ref)
        store.put(scope, 'employer_account', ref, {**record, 'state': 'dispatching',
                  'registration_attempted': form['mode'] == 'register' or record.get('registration_attempted', False)})
        store.event(scope, run_id, 'account_action_started', {'tool': 'ensure_account', 'mode': form['mode'], 'credential_ref': ref})
        try:
            page.evaluate('window.__careerSubmitOnce=true')
            page.evaluate_handle('()=>window.__careerAccountElements.button').as_element().click(timeout=8000)
            try:
                page.wait_for_function("()=>!document.querySelector('input[type=password]') || /verify your email|check your (?:email|inbox)|verification code/i.test(document.body.innerText)", timeout=5000)
            except Exception:
                pass
        finally:
            page.evaluate('window.__careerSubmitOnce=false')
        # Password disappearance alone does not prove an account exists or a job
        # was submitted. Return to inspection; only a recognized application step
        # can establish continuation.
        if account_reference(scope, page.url, email) != ref:
            raise AccountUnavailable('Account redirect requires an observed tenant binding')
        verification = page.evaluate("()=>/verify your email|check your (?:email|inbox)|verification code/i.test(document.body.innerText)")
        result = {'tool': 'ensure_account', 'status': 'verification_required' if verification else 'reobserve',
                  'blocker_code': 'account_verification' if verification else None, 'credential_ref': ref,
                  'reason': 'Inspect the resulting account/application step; no application submission is claimed'}
        store.put(scope, 'employer_account', ref, {**store.get(scope,'employer_account',ref),
                  'state': result['status'], 'updated_at': now()})
    except Exception:
        # Exceptions from browser/vault libraries can include input values.
        result = {**result, 'reason': 'Account operation stopped; inspect or reconcile before retrying', 'credential_ref': ref}
    store.event(scope, run_id, 'account_action_result', result)
    return result
