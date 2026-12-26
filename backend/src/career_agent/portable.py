"""Offline, single-candidate transfer. Only open archives you trust."""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
from collections import Counter
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from .profile_facts import MEDIA_TYPES

VERSION = 1
DATABASES = ('application.db', 'episodic.db')
PROFILE = 'apply-profile.json'
FILES = {*DATABASES, PROFILE, 'finder-preferences.json', 'letter-template.md',
         'criteria.yaml', 'finder-seed-boards.txt', 'evals/labels.csv', 'evals/label-set.csv'}
LIMIT = 4 * 1024**3


def allowed(name):
    path = PurePosixPath(name)
    if any(':' in part or part.endswith((' ', '.')) or PureWindowsPath(part).is_reserved() for part in path.parts):
        return False
    if path.is_absolute() or '..' in path.parts or '\\' in name or str(path) != name:
        return False
    if name in FILES:
        return True
    if any(p.startswith('.') or '.pre-' in p or '.bak' in p
                                  or 'backup' in p.lower() for p in path.parts):
        return False
    if len(path.parts) == 1:
        return path.suffix.lower() == '.pdf'
    folder = path.parts[0]
    if folder == 'submission-receipts':
        return (len(path.parts) == 2 and path.suffix == '.png' and len(path.stem) == 32
                and all(c in '0123456789abcdef' for c in path.stem))
    if folder == 'uploads':
        return len(path.parts) == 2 and path.suffix.lower() in MEDIA_TYPES
    if folder == 'private':
        return len(path.parts) == 2 and path.suffix.lower() in ('.pdf', '.docx')
    return folder in ('apply-uploads', 'apply-documents') and path.suffix.lower() == '.pdf'


def digest(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def normalize_record(record, counts, relocate):
    kind = record['kind']
    counts['records.' + kind] += 1
    payload = json.loads(record['payload'])
    if kind == 'apply_card':
        counts['cards.' + payload['status']] += 1
        for answer in payload.get('answers', {}).values():
            counts['answer_slots'] += 1
            counts['answered'] += answer.get('value') not in (None, '', [])
            counts['answer_sources'] += bool(answer.get('source'))
            counts['answer_evidence'] += len(answer.get('evidence') or [])
        for key, path in payload.get('files', {}).items():
            payload['files'][key] = relocate(path, payload['hashes'][key])
            counts['attachments'] += 1
    elif kind == 'application':
        counts['submissions'] += payload['status'] == 'submitted'
    elif kind == 'application_profile':
        counts['profile_answers'] += len(payload.get('answers', {}))
    elif kind in ('document', 'profile_document') and payload.get('original_file'):
        original = payload['original_file']
        relocate('uploads/' + original['storage_key'], original['sha256'])
    elif kind == 'settings':
        if record['id'] in ('preferences', 'finder_criteria'):
            counts['preferences'] += len(payload.get('selections', payload))
        if record['id'] == 'label_batch' and PureWindowsPath(str(payload.get('source'))).as_posix().endswith('/evals/label-set.csv'):
            payload['source'] = relocate(payload['source'])
    record['payload'] = payload


def inventory(root, destination=None):
    """Compare logical rows and files independently of the machine's data path."""
    counts = Counter()
    hashes = {}
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root).as_posix()
        if path.is_symlink() and allowed(name):
            raise ValueError('Symlinks are not portable.')
        if allowed(name) and path.is_file() and name not in DATABASES:
            hashes[name] = digest(path)

    def relocate(value, expected=None):
        parts = PureWindowsPath(value).parts
        for i in range(len(parts)):
            name = '/'.join(parts[i:])
            if name in hashes:
                if expected and hashes[name] != expected:
                    raise ValueError('Attachment hash mismatch.')
                return str(destination / name) if destination else name
        raise ValueError(f'Missing or unsupported attachment: {Path(value).name}')

    if PROFILE in hashes:
        profile = json.loads((root / PROFILE).read_bytes())
        counts['profile_fields'] = len(profile)
        counts['standard_answers'] = len(profile.get('standard_answers', []))
        if profile.get('resume_pdf'):
            profile['resume_pdf'] = relocate(profile['resume_pdf'])
            if destination:
                (root / PROFILE).write_text(json.dumps(profile), encoding='utf-8')
            hashes[PROFILE] = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
    if 'finder-preferences.json' in hashes:
        counts['finder_preferences'] = len(json.loads((root / 'finder-preferences.json').read_bytes()))

    for filename in DATABASES:
        if not (root / filename).is_file():
            raise ValueError(f'Missing {filename}')
        with closing(sqlite3.connect(root / filename)) as db, db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Corrupt profile database.')
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
            for table, in tables:
                if not table.isidentifier():
                    raise ValueError('Invalid table name.')
                checksum = hashlib.sha256()
                rows = db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
                columns = [col[0] for col in rows.description]
                counts[table] = 0
                for row in rows:
                    record = dict(zip(columns, row))
                    owner = (table == 'records' and record['kind'] == 'workspace' and record['id'] == 'private_profile'
                             and record['scope'] == '' and json.loads(record['payload']).get('scope') == 'local-candidate')
                    if record.get('scope') not in (None, 'local-candidate') and not owner:
                        raise ValueError('Use one local candidate per data directory.')
                    if table == 'runs' and record['status'] in ('queued', 'running'):
                        raise ValueError('Finish pending runs before transferring a profile.')
                    counts[table] += 1
                    if table == 'profile_facts':
                        counts['provenance.' + record['source_kind']] += 1
                    if table == 'records':
                        normalize_record(record, counts, relocate)
                        kind, payload = record['kind'], record['payload']
                        if destination and (kind == 'apply_card' or record['id'] == 'label_batch'):
                            db.execute('UPDATE records SET payload=? WHERE kind=? AND id=? AND scope=?',
                                       (json.dumps(payload), kind, record['id'], record['scope']))
                    checksum.update(json.dumps(record, sort_keys=True).encode())
                hashes['table/' + table] = checksum.hexdigest()
    counts['files'] = len(hashes) - sum(k.startswith('table/') for k in hashes) + len(DATABASES)
    return {'counts': dict(counts), 'hashes': hashes}


def export_profile(root, archive, *, include_receipts=True):
    if archive.suffix != '.careerprofile' or archive.resolve().is_relative_to(root.resolve()):
        raise ValueError('Choose a .careerprofile file outside the data directory.')
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        stage = Path(tmp) / 'data'
        stage.mkdir()
        for path in root.rglob('*'):
            name = path.relative_to(root).as_posix()
            if not allowed(name):
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError('Expected regular profile files.')
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if name in DATABASES:
                with closing(sqlite3.connect(path)) as db:
                    db.execute('VACUUM INTO ?', (str(target),))
            else:
                shutil.copyfile(path, target)
        report = inventory(stage)
        if inventory(root) != report:
            raise ValueError('Source changed. Stop the app and retry.')
        if not include_receipts and report['counts'].get('records.submission_receipt'):
            with closing(sqlite3.connect(stage / 'application.db')) as db:
                db.execute('PRAGMA trusted_schema=OFF')
                db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
                db.execute("DELETE FROM records WHERE kind='submission_receipt'")
                db.commit()
                db.execute('VACUUM')
        if not include_receipts:
            for shot in (stage / 'submission-receipts').glob('*.png'):
                shot.unlink()
            report = inventory(stage)
        files = {p.relative_to(stage).as_posix(): digest(p) for p in stage.rglob('*') if p.is_file() and allowed(p.relative_to(stage).as_posix())}
        if sum((stage / name).stat().st_size for name in files) > LIMIT:
            raise ValueError('Profile exceeds 4 GiB.')
        output = Path(tmp) / 'archive'
        with ZipFile(output, 'x', ZIP_DEFLATED) as bundle:
            bundle.writestr('manifest.json', json.dumps(dict(version=VERSION, files=files, **report)))
            for name in files:
                bundle.write(stage / name, name)
        output.chmod(0o600)
        os.link(output, archive)
    return report['counts']


def import_profile(archive, root, replace=False, *, validate=None, max_bytes=LIMIT, before_install=None):
    if root.is_symlink() or archive.resolve().is_relative_to(root.resolve()):
        raise ValueError('Use a separate data directory.')
    root = root.resolve()
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt = '.import-sha256'
    fingerprint = digest(archive)
    if root.exists() and any(root.iterdir()):
        if all((root / name).is_file() for name in DATABASES) and (root / receipt).is_file() and (root / receipt).read_text(encoding='utf-8') == fingerprint:
            return 'Already imported. Kept local changes.'
        if not replace:
            raise ValueError('Non-empty directory. Choose a new profile or pass --replace.')
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp) / 'data'
        stage.mkdir(mode=0o700)
        with ZipFile(archive) as bundle:
            if bundle.getinfo('manifest.json').file_size > 16 * 1024**2:
                raise ValueError('Oversize manifest.')
            manifest = json.loads(bundle.read('manifest.json'))
            if not isinstance(manifest, dict) or type(manifest.get('version')) is not int:
                raise ValueError('Invalid profile version.')
            if manifest.get('version') != VERSION:
                raise ValueError(f"Unsupported profile version {manifest.get('version')}. Expected {VERSION}.")
            files = manifest['files']
            if (not isinstance(files, dict) or sorted(bundle.namelist()) != sorted([*files, 'manifest.json'])
                    or not all(map(allowed, files))
                    or sum(info.file_size for info in bundle.infolist()) > max_bytes + 16 * 1024**2):
                raise ValueError('Invalid profile contents.')
            for name, expected in files.items():
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(name) as source, target.open('xb') as out:
                    shutil.copyfileobj(source, out)
                target.chmod(0o600)
                if digest(target) != expected:
                    raise ValueError('Profile checksum mismatch.')
        if validate:
            validate(stage)
        inventory(stage, root)
        report = inventory(stage)
        if report != {key: manifest[key] for key in report}:
            raise ValueError('Restored profile differs from manifest.')
        (stage / receipt).write_text(fingerprint, encoding='utf-8')
        if before_install:
            before_install(stage)
        backup = None
        if root.exists() and replace:
            backup = root.with_name(root.name + '.backup-' + uuid.uuid4().hex)
            root.rename(backup)
        try:
            stage.rename(root)
        except OSError:
            if backup:
                backup.rename(root)
            raise
        if backup:
            print(f'Previous directory retained at {backup}')
        return report['counts']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export')
    export.add_argument('root', type=Path)
    export.add_argument('archive', type=Path)
    restore = commands.add_parser('import')
    restore.add_argument('archive', type=Path)
    restore.add_argument('root', type=Path)
    restore.add_argument('--replace', action='store_true')
    verify = commands.add_parser('compare')
    verify.add_argument('source', type=Path)
    verify.add_argument('restored', type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'compare':
            a, b = inventory(args.source), inventory(args.restored)
            print('category\tsource\trestored')
            for key in sorted(a['counts'].keys() | b['counts'].keys()):
                print(key, a['counts'].get(key, 0), b['counts'].get(key, 0), sep='\t')
            if a != b:
                raise ValueError('File or record mismatch.')
            print('All table and file hashes match after path normalization.')
        elif args.command == 'export':
            print(json.dumps(export_profile(args.root, args.archive)))
        else:
            print(json.dumps(import_profile(args.archive, args.root, args.replace)))
    except (ValueError, KeyError, OSError, BadZipFile, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
