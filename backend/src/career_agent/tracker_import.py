"""Record existing applications without creating a job or preparing a submission."""
import csv
import hashlib
import io
import json
from datetime import date

from pydantic import Field

from .costs import midnight
from .models import StrictModel
from .store import ident, now


class HistoryImport(StrictModel):
    csv_text: str = Field(min_length=1, max_length=500_000)


def import_history(store, scope, body: HistoryImport):
    reader = csv.reader(io.StringIO(body.csv_text.lstrip('\ufeff')), strict=True)
    today = date.today()
    records = {}
    try:
        if [key.strip().lower() for key in next(reader, [])] != ['company', 'role', 'date']:
            raise ValueError('Use the CSV header company,role,date.')
        for fields in reader:
            if not fields:
                continue
            if len(fields) != 3 or not all(0 < len(value.strip()) <= 200 for value in fields):
                raise ValueError(f'Check company, role and date on line {reader.line_num}.')
            company, title, day = map(str.strip, fields)
            try:
                applied = date.fromisoformat(day)
            except ValueError:
                raise ValueError(f'Use YYYY-MM-DD on line {reader.line_num}.') from None
            if applied.isoformat() != day:
                raise ValueError(f'Use YYYY-MM-DD on line {reader.line_num}.')
            if not date(1900, 1, 1) <= applied <= today:
                raise ValueError(f'Enter a past date or today on line {reader.line_num}.')
            stamp = midnight(applied)
            identity = json.dumps([company.casefold(), title.casefold(), applied.isoformat()])
            key = 'external:' + hashlib.sha256(identity.encode()).hexdigest()[:24]
            records[key] = dict(job_id=key, job=dict(company=company, title=title), version=1,
                                status='submitted', submitted_at=stamp, updated_at=stamp,
                                events=[dict(id=ident(), origin='user_report', status='submitted',
                                             occurred_at=stamp, evidence=dict(kind='user_report', text='Imported application history'))])
    except csv.Error:
        raise ValueError(f'Check the CSV formatting near line {reader.line_num}.') from None
    if not records:
        raise ValueError('Include at least one application after the CSV header.')
    with store.db() as db:
        count = db.executemany('INSERT INTO records(scope,kind,id,payload,created_at) VALUES (?,?,?,?,?) ON CONFLICT(scope,kind,id) DO NOTHING',
                               [(scope, 'application', key, json.dumps(row), now()) for key, row in records.items()])
        return {'added': count.rowcount}
