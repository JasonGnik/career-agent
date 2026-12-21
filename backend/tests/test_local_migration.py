import json

import pytest

from career_agent.accounts import verify
from career_agent.local_migration import legacy_accounts, migrate
from career_agent.store import Store
from career_agent.submission_mode import APPROVAL_MARKER, submit_enabled


def test_copy_verified_profile_and_relocate_files_without_inheriting_approval(tmp_path):
    local = tmp_path / 'old accounts'
    old = local / 'daisy'
    password = 'sample password'
    verify(old, password, True)
    source = old / 'data'
    Store(source).put('local-candidate', 'settings', 'preferences', {'city': 'Austin'})
    (source / 'private').mkdir()
    pdf = source / 'private' / 'fixture.pdf'
    pdf.write_bytes(b'%PDF-1')
    (source / 'apply-profile.json').write_text(json.dumps({'resume_pdf': str(pdf)}))
    (source / 'provider.json').write_text('{"GEMINI_API_KEY":"fixture"}')
    (source / APPROVAL_MARKER).touch()
    (local / 'other').mkdir()
    assert legacy_accounts(local) == ['daisy']
    data = tmp_path / 'new' / 'data'
    with pytest.raises(ValueError, match='Incorrect'):
        migrate(local, 'daisy', 'wrong password', data)
    assert not data.exists()
    migrate(local, 'daisy', password, data)
    assert Store(data).get('local-candidate', 'settings', 'preferences')['city'] == 'Austin'
    assert json.loads((data / 'apply-profile.json').read_text()) == {'resume_pdf': str(data / 'private/fixture.pdf')}
    assert (data / 'provider.json').read_bytes() == (source / 'provider.json').read_bytes()
    assert not submit_enabled(data) and not (data / APPROVAL_MARKER).exists()
    assert (source / APPROVAL_MARKER).is_file() and pdf.is_file()
    assert json.loads((source / 'apply-profile.json').read_text()) == {'resume_pdf': str(pdf)}
    with pytest.raises(ValueError, match='empty desktop'):
        migrate(local, 'daisy', password, data)
