import hashlib
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import Field

from .deck_intake import private_apply_path
from .models import StrictModel
from .receipts import KIND
from .store import ident, now


class Mistake(StrictModel):
    field_id: str | None = None
    note: str = Field(default='', max_length=1000)


def receipt_router(store, scope):
    router = APIRouter(prefix='/tracker/receipts')

    @router.get('/{attempt}')
    def receipt(attempt: str):
        item = store.get(scope, KIND, attempt)
        if not item:
            raise HTTPException(404, 'Receipt unavailable.')
        return item

    @router.get('/{attempt}/screenshot')
    def screenshot(attempt: str):
        metadata = receipt(attempt).get('screenshot')
        if not metadata:
            raise HTTPException(404, 'Screenshot unavailable.')
        try:
            data = private_apply_path(store, 'submission-receipts', attempt + '.png').read_bytes()
        except (ValueError, OSError):
            raise HTTPException(404, 'Screenshot unavailable.') from None
        if hashlib.sha256(data).hexdigest() != metadata['sha256']:
            raise HTTPException(409, 'Screenshot changed since capture.')
        return Response(data, media_type='image/png', headers={'Cache-Control': 'no-store'})

    @router.post('/{attempt}/flags')
    def flag(attempt: str, mistake: Mistake):
        with store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            key = (scope, KIND, attempt)
            row = db.execute('SELECT payload FROM records WHERE scope=? AND kind=? AND id=?', key).fetchone()
            if not row:
                raise HTTPException(404, 'Receipt unavailable.')
            item = json.loads(row[0])
            if mistake.field_id is not None and not any(f['id'] == mistake.field_id for f in item['fields']):
                raise HTTPException(422, 'Unknown receipt field.')
            flags = item['flags']
            if not any(f['field_id'] == mistake.field_id for f in flags):
                flags.append(dict(id=ident(), field_id=mistake.field_id, note=mistake.note.strip(), created_at=now()))
                db.execute('UPDATE records SET payload=? WHERE scope=? AND kind=? AND id=?', (json.dumps(item), *key))
            return flags

    return router
