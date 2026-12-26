"""Opt-in account vault and per-step evidence for the product wizard."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import Browser

from career_agent import account_gate
from career_agent.store import Store
from career_agent.workday_accounts import WorkdayAccount


@contextmanager
def account_for(vault: Path, posting, email):
    """Serialize account creation and reserve the password before sending the registration."""
    vault = vault.resolve()
    host = posting.host
    ledger = vault / 'ledger.jsonl'
    if not ledger.exists():
        with account_gate.local_account(vault, posting, email) as account:
            yield account
        return
    with (vault / 'lock').open('a') as lock:
        def lookup():
            entries = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
            return [entry for entry in entries if entry['site'] == host]

        # A saved password is read under its vault lock. Only registration and updates
        # need to serialize with other tenants using the append-only ledger.
        try:
            previous = lookup()
        except json.JSONDecodeError:
            previous = []
        if not previous or posting.ats == 'oracle':
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = lookup()
        if len(previous) > 1 or previous and previous[0]['email'] != email:
            raise ValueError('Candidate identity conflict')

        recorded = bool(previous)

        def record(path):
            with ledger.open('a') as out:
                print(json.dumps(dict(site=host, email=email, password_file=path)), file=out, flush=True)
                os.fsync(out.fileno())

        class CandidateAccount(WorkdayAccount):
            def fill_password(self, controls, *, creating, **options):
                nonlocal recorded
                if creating and recorded:
                    raise ValueError('A registration already exists for this site.')
                super().fill_password(controls, creating=creating, **options)
                if creating:
                    record(str(self.path))
                    recorded = True

            def mark(self, status):
                if status != self.status():
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    super().mark(status)

        account = CandidateAccount(vault, host, email)
        if previous and posting.ats != 'oracle':
            path = previous[0].get('password_file')
            if not path or not Path(path).resolve().is_relative_to(vault):
                raise ValueError('Account outside vault')
            account.path = Path(path).resolve()
            status = account.status()
            if not status:
                raise ValueError('Account missing from vault')
            # A resumed registration can still write recovery credentials.
            if status != 'signed_in':
                fcntl.flock(lock, fcntl.LOCK_EX)
                if lookup() != previous:
                    raise ValueError('Candidate identity changed during sign-in')

        elif not previous:
            if account.status():
                raise ValueError('Unreconciled account in vault')
            if posting.ats == 'oracle':
                record(None)
        yield account


def candidate_wizard(data, card, form, event, instrument, capture, save, dom):
    store = Store(data)
    with store.db() as db:
        [(scope,)] = db.execute("SELECT DISTINCT scope FROM records WHERE kind='apply_card'").fetchall()
    vault = Path(os.environ['READINESS_ACCOUNTS'])
    create = Browser.new_context
    steps = []

    def account(root, posting, email):
        if email != os.environ['READINESS_EMAIL']:
            raise ValueError('Unexpected candidate identity')
        return account_for(vault, posting, email)

    def context(browser, **options):
        ctx = create(browser, **options)
        instrument(ctx, form.apply_url, candidate=True)
        close = browser.close

        def finish(*args, **kwargs):
            try:
                if ctx.pages:
                    capture(ctx.pages[0])
            finally:
                close(*args, **kwargs)
        browser.close = finish
        return ctx

    def step(page, title, fields, draft, rows, gaps):
        steps.append(title)
        name = f'step-{len(steps)}'
        save(name, dict(title=title, rows=rows, fields=[f.model_dump() for f in fields],
                        answers=draft.model_dump()['answers'], gaps=gaps, dom=page.evaluate(dom)))
        page.screenshot(path=name + '.png', full_page=True, timeout=6000, mask=[page.locator(account_gate.MASK)])

    with patch.object(Browser, 'new_context', context):
        return account_gate.run(store, scope, card, form, Path('product.png'), event, account_for=account,
                                mail=Path(os.environ['READINESS_MAIL']), observe=step)
