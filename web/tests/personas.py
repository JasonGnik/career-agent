"""Run `xvfb-run -a uv run python ../web/tests/personas.py` from backend/.

Install web dependencies and Python Playwright Chromium first. Run on a
disposable display or unset DISPLAY for headless mode. The suite binds only
loopback ports 3673 and 8673 and saves local evidence under artifacts/verify-skill.

Timers start with navigation and include screenshots. Clicks exclude typing
and programmatic file selection. A step lasting over two seconds, a click
outside the viewport or page overflow flags possible friction for video review.

Use an isolated accounts-enabled Next build and local accounts gateway. Only
Finder's external run and employer forms are fixtures. No provider credentials.
"""
import json
import os
import re
import secrets
import shutil
import socket
import statistics
import subprocess
import sys
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from career_agent.apply_deck import enqueue_prep
from career_agent.finder.backlog import Backlog
from career_agent.store import Store, now

ROOT = Path(__file__).resolve().parents[2]
WEB = 'http://127.0.0.1:3673'
API = 'http://127.0.0.1:8673'
SCOPE = 'local-candidate'
PEOPLE = [
    ('Pip', 'Welder', 'Entry level', 1, 'Repaired stainless steel pipe joints'),
    ('Koa', 'Data Analyst', 'Associate', 3, 'Built SQL reporting dashboards'),
    ('Jin', 'Registered Nurse', 'Mid-Senior level', 8, 'Coordinated hospital discharge plans'),
    ('Rue', 'Product Designer', 'Director', 15, 'Led a team building accessible interfaces'),
    ('Cleo', 'Chef', 'Mid-Senior level', 7, 'Planned seasonal catering menus'),
    ('Uma', 'Software Engineer', 'Internship', 0, 'Tested Python web applications'),
]


@contextmanager
def serve(command, cwd, env, port):
    with subprocess.Popen(command, cwd=cwd, env=env) as proc:
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError(f'Server exited on {port}')
                with socket.socket() as sock:
                    if not sock.connect_ex(('127.0.0.1', port)):
                        break
                time.sleep(.1)
            else:
                raise TimeoutError(f'Port {port} did not open')
            yield
        finally:
            proc.terminate()
            proc.wait(timeout=60)


def openings(data, role):
    store = Store(data)
    Backlog(store, SCOPE)
    for i, company in enumerate(['Example Studio', 'Sample Works'], start=1):
        url = f'https://job-boards.greenhouse.io/example/jobs/{i}'
        job = dict(company=company, title=role, location='Chicago, IL', url=url,
                   employer_url=url, description=f'Join our team as a {role}.')
        with store.db() as db:
            db.execute("""INSERT INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
                VALUES (?,?,'sample',?,?,'fixture',?,?,'saved')""", (i, SCOPE, url, company, json.dumps(job), now()))
        enqueue_prep(store, SCOPE, i, offline=True)


def verify_fill(data, first, folder):
    store = Store(data)
    with store.db() as db:
        attempts = db.execute("SELECT COUNT(*) FROM records WHERE kind='submission_attempt'").fetchone()[0]
        spend = db.execute("SELECT COALESCE(SUM(COALESCE(actual,reserved)),0) FROM charges").fetchone()[0]
        cards = [json.loads(row[0]) for row in db.execute("SELECT payload FROM records WHERE kind='apply_card'")]
    assert attempts == 0 and all(not c.get('submitted_at') and not c.get('submit_clicked') for c in cards)
    assert sorted(c['status'] for c in cards) == ['dry_run_filled', 'rejected_by_user']
    filled = next(c for c in cards if c['status'] == 'dry_run_filled')
    fields = {row['id']: row for row in filled['readback']}
    required = [field['id'] for field in filled['form']['fields'] if field['required']]
    assert required and all(fields[key]['status'] == 'filled' for key in required)
    assert fields['first']['value'] == first
    assert spend == 0
    shutil.copy(next((data / 'apply-screenshots').glob('*.png')), folder / 'dry-run.png')
    return dict(model_usd=spend, attempts=attempts, required=required, readback=filled['readback'])


def journey(browser, accounts, out, person, mobile):
    first, role, level, years, work = person
    name = first + ' Example'
    email = first.lower() + '@example.com'
    user = first.lower() + ('-mobile' if mobile else '-desktop')
    password = secrets.token_urlsafe(16)
    folder = out / user
    folder.mkdir()
    viewport = dict(width=390, height=844) if mobile else dict(width=1440, height=900)
    context = browser.new_context(base_url=WEB, service_workers='block', viewport=viewport,
                                  is_mobile=mobile, has_touch=mobile, record_video_dir=folder)
    page = context.new_page()
    page.set_default_timeout(6000)
    errors = []
    steps = []
    friction = []
    clicks = []
    start = time.monotonic()
    result = dict(user=user, role=role, viewport=viewport, errors=errors, friction=friction,
                  actions=clicks, steps=steps, completed=False)

    def elapsed():
        return round((time.monotonic() - start) * 1000)

    def route_request(route):
        url = urlsplit(route.request.url)
        if url.netloc != urlsplit(WEB).netloc or '/submit' in url.path:
            errors.append(f'Blocked {url.netloc}{url.path}')
            return route.abort()
        if url.path == '/api/finder/status':
            return route.fulfill(json=dict(ready=True, live_enabled=True, message=''))
        run = dict(id='sample', routes=['freehire_search'], target_count=2)
        if url.path == '/api/finder/runs':
            criteria = route.request.post_data_json['criteria']
            assert role in criteria['custom_roles'] + criteria['role_categories']
            openings(accounts / user / 'data', role)
            return route.fulfill(status=202, json=dict(run, status='queued'))
        if url.path == '/api/finder/runs/sample/events':
            return route.fulfill(json=dict(events=[], has_more=False, run=dict(run, status='completed', outcome=dict(saved=2))))
        return route.continue_()

    def step(label, capture=False):
        overflow = page.evaluate('document.documentElement.scrollWidth - innerWidth')
        if overflow > 1:
            friction.append(f'{label} overflow {overflow}px')
        if steps and elapsed() - steps[-1]['ms'] > 2000:
            friction.append(f"Wait >2s from {steps[-1]['label']} to {label}")
        steps.append(dict(label=label, ms=elapsed(), clicks=len(clicks)))
        if capture:
            page.screenshot(path=folder / (label + '.png'), full_page=True)

    def click(locator):
        if not locator.evaluate("""e => {
            const b=e.getBoundingClientRect()
            return b.top>=0 && b.bottom<=innerHeight && b.left>=0 && b.right<=innerWidth
        }"""):
            friction.append(f'Scroll to {locator.inner_text()} at {steps[-1]["label"]}')
        clicks.append(dict(label=locator.inner_text(), ms=elapsed()))
        locator.click()

    def button(text):
        return page.get_by_role('button', name=text, exact=True)

    def link(text):
        click(page.get_by_role('link', name=text, exact=True))

    context.route('**/*', route_request)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('response', lambda res: errors.append(f'{res.status} {urlsplit(res.url).path}')
            if res.status >= 400 and not (res.url.endswith('/api/account') and res.status == 401) else None)
    try:
        page.goto('/')
        expect(button('Create account')).to_be_enabled()
        step('register')
        click(button('Create account'))
        for action in ('Create account', 'Sign in'):
            page.get_by_label('Username').fill(user)
            page.get_by_label('Password', exact=True).fill(password)
            if action == 'Create account':
                with page.expect_response('**/api/profile/intake/status'):
                    click(button(action))
                click(button(re.compile('Sign out')))
                expect(button('Sign in')).to_be_enabled()
                step('login')
            else:
                click(button(action))
        link('Start the interview')
        file = page.get_by_label('Resume file')
        resume = f'{name}\n{role}\n{email}\nChicago, IL\nExperience\n{role} at Example Group\n- {work}.'
        file.set_input_files(dict(name='synthetic.txt', mimeType='text/plain', buffer=resume.encode()))
        page.get_by_text('synthetic.txt', exact=True).wait_for()
        page.locator('fieldset[data-step=resume] [inert]').wait_for(state='detached')
        step('resume', True)
        choices = {
            'levels.keep': level, 'employment_types': 'Full-time', 'locations.tiers': 'Chicago, IL',
            'willing_to_relocate': 'No', 'salary_expectation': 'Decide per job', 'start_date': 'Immediately',
            'work_authorization.status': 'US citizen', 'work_authorization.needs_sponsorship': 'No',
            'clearance.held': 'None', 'clearance.will_obtain': 'No', 'degree.held': 'Bachelor’s',
        }
        inputs = {
            'legal_name': [name, email, '312-555-0101', 'United States', '+1'],
            'city': ['100 Example Street', 'Chicago', 'Illinois', '60601', 'United States', 'United States'],
            'years.experience': [str(years)], 'experience_summary': [work + '.'],
        }
        current = page.locator('fieldset[data-step]:has(> [aria-hidden=false])')
        for _ in range(40):
            key = current.get_attribute('data-step')
            step(key)
            skip = button('Skip remaining disclosures')
            if key.startswith('eeo_') and skip.is_visible():
                click(skip)
                break
            if key == 'target_roles':
                page.get_by_label('Job title').fill(role)
            if key in choices:
                option = button(choices[key])
                single_pick = current.get_by_text('Choose an answer to continue.').is_visible()
                if single_pick or option.get_attribute('aria-pressed') != 'true':
                    click(option)
                if single_pick:
                    expect(current).not_to_have_attribute('data-step', key)
                    continue
            if key in inputs:
                for i, value in enumerate(inputs[key]):
                    field = current.locator('input').nth(i)
                    if field.input_value() != value:
                        field.fill(value)
            advance = button(re.compile('^(Next|Review profile)$'))
            last = advance.inner_text().strip() == 'Review profile'
            click(advance)
            if last:
                break
            expect(current).not_to_have_attribute('data-step', key)
        confirm = button(re.compile('Confirm profile'))
        expect(confirm).to_be_enabled()
        step('review', True)
        click(confirm)
        search = button('Find jobs')
        expect(search).to_be_enabled()
        step('search', True)
        with page.expect_response('**/api/apply-deck') as deck:
            click(search)
        if deck.value.json().get('submit_enabled') is not False:
            raise RuntimeError('Dry run required')
        expect(button('No')).to_be_enabled(timeout=15000)
        step('posting', True)
        click(button('No'))
        with page.expect_response('**/api/apply-deck/*/decision') as rejected:
            click(button('No'))
        assert rejected.value.ok
        yes = button('Yes — Dry run')
        expect(yes).to_be_enabled()
        step('approve', True)
        with page.expect_response('**/api/apply-deck/*/decision') as approved:
            click(yes)
        assert approved.value.ok
        page.get_by_text(re.compile('Filled, not submitted')).first.wait_for(timeout=18000)
        history = re.compile(r'/api/(state|applications/history)$')
        with page.expect_response(history) as activity:
            link('Tracker')
        assert activity.value.ok
        result['history_endpoint'] = urlsplit(activity.value.url).path
        result.update(first_application_ms=elapsed(), first_application_clicks=len(clicks))
        step('tracker', True)
        result.update(verify_fill(accounts / user / 'data', first, folder))
        link('Settings')
        link('Daily cap and cover letter in Profile')
        click(button(re.compile('^Cover letter voice')))
        page.get_by_role('textbox', name='Cover letter voice').fill('Use plain language.')
        click(button('Save answer'))
        voice = button(re.compile('^Cover letter voice Use plain language'))
        expect(voice).to_be_visible()
        page.reload()
        expect(voice).to_be_visible()
        step('settings', True)
        result.update(completed=True)
    except Exception as error:
        traceback.print_exc()
        errors.append(str(error) or type(error).__name__)
        print(page.locator('body').inner_text()[-2200:], flush=True)
        step('stopped', True)
    finally:
        result.update(total_ms=elapsed(), clicks=len(clicks))
        context.close()
        (folder / 'result.json').write_text(json.dumps(result, indent=2))
        print(user, result['completed'], result['total_ms'], len(clicks), friction, flush=True)
    return result


def main():
    if not __debug__:
        raise SystemExit('Run Python without -O so quality assertions execute.')
    if 'CAREER_ALLOW_SUBMIT' in os.environ or os.getenv('DISPLAY', '').split(':')[-1].split('.')[0] == '4':
        raise SystemExit("Use a fresh xvfb display and leave submission disabled.")
    for port in (3673, 8673):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('127.0.0.1', port))
    with TemporaryDirectory() as temp:
        root = Path(temp)
        accounts = root / 'accounts'
        env = {k: os.environ[k] for k in ['HOME', 'PATH', 'DISPLAY', 'XAUTHORITY'] if k in os.environ}
        env.update(CAREER_WEB_PORT='3673', CAREER_ACCOUNTS_DIR=str(accounts), CAREER_BROWSER_PROFILE='0',
                   CAREER_ALLOW_LIVE='0', PYTHONPATH=str(ROOT / 'backend/src'), CAREER_API_ORIGIN=API,
                   NEXT_PUBLIC_CAREER_ACCOUNTS='1', NEXT_TELEMETRY_DISABLED='1')
        out = ROOT / 'artifacts/verify-skill' / time.strftime('personas-%Y%m%d-%H%M%S')
        out.mkdir(parents=True)
        print(out, flush=True)
        # Keep the accounts flag and API origin out of ordinary Next builds.
        web = root / 'web'
        shutil.copytree(ROOT / 'web/app', web / 'app')
        shutil.copytree(ROOT / 'web/node_modules', web / 'node_modules', symlinks=True)
        for name in ['next.config.ts', 'package.json', 'package-lock.json', 'tsconfig.json', 'next-env.d.ts']:
            shutil.copy(ROOT / 'web' / name, web)
        subprocess.run(['npm', 'run', 'build'], cwd=web, env=env, check=True)
        nextjs = ['node_modules/.bin/next', 'start', '--hostname', '127.0.0.1', '--port', '3673']
        api = [sys.executable, '-m', 'uvicorn', '--factory', 'career_agent.accounts:serve',
               '--host', '127.0.0.1', '--port', '8673', '--no-access-log']
        with (serve(api, ROOT / 'backend', env, 8673), serve(nextjs, web, env, 3673),
              sync_playwright() as pw):
            browser = pw.chromium.launch(headless=not bool(os.getenv('DISPLAY')))
            runs = [journey(browser, accounts, out, p, m) for p in PEOPLE for m in (False, True)]
            browser.close()
        passed = [r for r in runs if r['completed'] and not r['errors']]
        summary = dict(passed=len(passed), total=len(runs), friction=sum(len(r['friction']) for r in runs))
        if passed:
            for key in ('first_application_ms', 'first_application_clicks', 'total_ms', 'clicks', 'model_usd'):
                summary[key] = statistics.median(r[key] for r in passed)
        print(summary)
        (out / 'summary.json').write_text(json.dumps(summary, indent=2))
        if len(passed) != len(runs):
            raise SystemExit(1)


if __name__ == '__main__':
    main()
