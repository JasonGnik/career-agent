from typing import Literal

from fastapi import APIRouter, HTTPException, UploadFile

from . import voice_call, voice_provider, voice_usage
from .config import settings
from .interview_intake import interview
from .models import StrictModel
from .voice_resume import import_resume, prepare_call

Provider = Literal['gemini', 'openai']


class Session(StrictModel):
    provider: Provider


def voice_router(store, scope):
    router = APIRouter(prefix='/profile/voice')
    root = store.app_path.parent

    def credential(provider):
        config = settings(root)
        if config['CAREER_ALLOW_LIVE'] != '1':
            raise HTTPException(403, 'Live calls are disabled on this server.')
        name = provider.upper() + '_API_KEY'
        if not (key := config[name].strip()):
            raise HTTPException(409, f'Configure {name} for this workspace.')
        return key

    @router.get('')
    def availability():
        config = settings(root)
        return dict(live_enabled=config['CAREER_ALLOW_LIVE'] == '1',
                    gemini=bool(config['GEMINI_API_KEY'].strip()), openai=bool(config['OPENAI_API_KEY'].strip()))

    @router.post('/session')
    async def session(body: Session):
        key = credential(body.provider)
        try:
            draft = await prepare_call(store, scope, body.provider, key)
        except RuntimeError as exc:
            raise HTTPException(502, 'Résumé extraction failed. Check model access and available credit.') from exc
        prompt = voice_call.instructions(draft)
        try:
            return await voice_provider.create_session(body.provider, key, prompt, voice_call.TOOL)
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from exc

    @router.get('/usage')
    def history():
        return store.all(scope, 'voice_usage')

    @router.post('/usage')
    def usage(body: voice_usage.Report):
        try:
            voice_usage.record_usage(store, scope, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post('/turn')
    def record(body: voice_call.VoiceTurn):
        draft = interview(store, scope, voice=body)
        return dict(draft=draft, guidance=voice_call.guidance(draft))

    @router.post('/resume')
    async def resume(provider: Literal['local', 'gemini', 'openai'], file: UploadFile):
        key = None if provider == 'local' else credential(provider)
        content = await file.read(5_000_001)
        if not content or len(content) > 5_000_000:
            raise HTTPException(422, 'Choose a nonempty résumé up to 5 MB.')
        try:
            return await import_resume(store, scope, provider, key, file.filename or '', content)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(502, 'Résumé extraction failed. Check model access and available credit.') from exc

    return router
