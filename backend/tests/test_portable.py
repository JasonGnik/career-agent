import hashlib
import json
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest
from career_agent.api import LOCAL_SCOPE, create_app
from career_agent.deck_answers import answer_memory, load_profile
from career_agent.portable import export_profile, import_profile, inventory
from career_agent.store import Store
from fastapi.testclient import TestClient


def test_no_tracked_profile_exports():
    paths = subprocess.check_output(['git', 'ls-files', '-z'], cwd=Path(__file__).resolve().parents[2])
    for name in paths.decode().lower().split('\0'):
        assert 'exports' not in Path(name).parts and not name.endswith('.careerprofile'), name


def populate(root, user, field, value):
    app = create_app(root)
    client = TestClient(app)
    result = client.post('/profile/onboarding/answers', json={'question_id': field, 'answer': value})
    assert result.is_success, result.text
    resume = b'%PDF-' + user.encode()
    path = root / 'private' / 'resume.pdf'
    path.parent.mkdir()
    path.write_bytes(resume)
    (root / 'apply-profile.json').write_text(json.dumps({'resume_pdf': str(path)}))
    upload = client.post('/profile/import/resume', files={'file': ('sample.txt', (user + ' builds reliable software systems.').encode(), 'text/plain')})
    assert upload.is_success, upload.text
    store = app.state.store
    store.put(LOCAL_SCOPE, 'settings', 'preferences', {'role': user})
    store.put(LOCAL_SCOPE, 'apply_answer', 'same-key', {'question': 'Preferred team?', 'answer': user})
    store.put(LOCAL_SCOPE, 'application', 'same-id', {'status': 'submitted'})
    store.put(LOCAL_SCOPE, 'apply_card', 'same-id', {
        'files': {'resume': str(path)}, 'hashes': {'resume': hashlib.sha256(resume).hexdigest()},
        'status': 'submitted', 'answers': {'team': {'value': user, 'source': 'user', 'evidence': [user]}},
    })
    (root / 'browser-profile').mkdir()
    (root / 'browser-profile/SingletonLock').symlink_to('excluded')
    for name in ('google/token.json', 'browser-profile/Cookies', 'provider.json', 'private/workday-accounts.json',
                 'apply-screenshots/example.png', 'worker.lock', 'application.db.bak', 'apply-profile.backup.json'):
        secret = root / name
        secret.parent.mkdir(exist_ok=True)
        secret.write_text('do-not-copy')


def test_independent_round_trips_and_switching(tmp_path):
    users = {'orchid': ('city', 'Miami'), 'cedar': ('target_roles', 'Architect')}
    for user, (field, value) in users.items():
        root = tmp_path / user
        populate(root, user, field, value)
        archive = tmp_path / (user + '.careerprofile')
        before = export_profile(root, archive)
        assert archive.stat().st_mode & 0o777 == 0o600
        with ZipFile(archive) as bundle:
            assert all(b'do-not-copy' not in bundle.read(name) for name in bundle.namelist())
        target = tmp_path / 'restored' / user
        after = import_profile(archive, target)
        print(user, {k: (n, after[k]) for k, n in before.items()})
        assert before == after and before['submissions'] == before['records.apply_answer'] == 1
        assert inventory(root) == inventory(target)
        assert 'Already imported' in import_profile(archive, target)

    for user in ('orchid', 'cedar', 'orchid'):
        target = tmp_path / 'restored' / user
        app = create_app(target)
        store = app.state.store
        field, value = users[user]
        other = next(name for name in users if name != user)
        setup = TestClient(app).get('/profile/onboarding').json()
        answers = {q['id']: q['answer'] for q in setup['questions']}
        assert answers[field] == value and not answers[users[other][0]]
        assert answer_memory(store, LOCAL_SCOPE)['same-key']['answer'] == user
        assert store.get(LOCAL_SCOPE, 'settings', 'preferences')['role'] == user
        card = store.get(LOCAL_SCOPE, 'apply_card', 'same-id')
        assert card['answers']['team']['evidence'] == [user]
        pdf = Path(load_profile(store, LOCAL_SCOPE)[1]['resume'])
        assert pdf == Path(card['files']['resume']) == target / 'private/resume.pdf'
        assert pdf.read_bytes() == b'%PDF-' + user.encode()
        assert [p.read_text() for p in (target / 'uploads').iterdir()] == [user + ' builds reliable software systems.']
        assert other.encode() not in store.app_path.read_bytes()


def test_no_overwrite_or_partial_restore(tmp_path):
    root, archive = tmp_path / 'data', tmp_path / 'data.careerprofile'
    Store(root)
    export_profile(root, archive)
    (root / 'keep').touch()
    with pytest.raises(ValueError, match='Non-empty'):
        import_profile(archive, root)
    for index, (version, name, error) in enumerate([
        (2, 'application.db', 'version'), (1, '../outside', 'contents'),
        (1, 'application.db', 'checksum'), (1, 'provider.json', 'contents'),
    ]):
        bad = tmp_path / str(index)
        with ZipFile(bad, 'w') as bundle:
            bundle.writestr('manifest.json', json.dumps({'version': version, 'files': {name: 'bad'}}))
            bundle.writestr(name, 'payload')
        with pytest.raises(ValueError, match=error):
            import_profile(bad, root, replace=True)
        assert (root / 'keep').exists()
    import_profile(archive, root, replace=True)
    assert not (root / 'keep').exists() and list(tmp_path.glob('data.backup-*/keep'))


def test_mixed_scope_fails_closed(tmp_path):
    root = tmp_path / 'mixed'
    Store(root).put('another', 'apply_answer', 'sample', {'answer': 'example'})
    with pytest.raises(ValueError, match='one local candidate'):
        export_profile(root, tmp_path / 'mixed.careerprofile')


def test_windows_paths_survive_transfer_without_drive_or_stream_entries(tmp_path):
    from career_agent.portable import allowed

    root = tmp_path / 'source'
    Store(root)
    (root / 'private').mkdir()
    (root / 'private' / 'resume.pdf').write_bytes(b'%PDF-1')
    (root / 'apply-profile.json').write_text(json.dumps({'resume_pdf': r'C:\Old\private\resume.pdf'}))
    archive = tmp_path / 'test.careerprofile'
    export_profile(root, archive)
    restored = tmp_path / 'new'
    import_profile(archive, restored)
    assert json.loads((restored / 'apply-profile.json').read_text())['resume_pdf'] == str(restored / 'private/resume.pdf')
    for name in ('C:drive.pdf', 'uploads/stream:file.pdf', 'private/con.pdf', 'uploads/../a.pdf', 'uploads\\x.pdf'):
        assert not allowed(name)
