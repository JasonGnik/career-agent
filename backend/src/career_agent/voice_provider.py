"""Mint short-lived browser credentials. Never forward a provider response wholesale."""
import httpx

MODELS = {'gemini': 'gemini-4-live', 'openai': 'gpt-realtime-2.1-mini'}


def openai_session(instructions, tool):
    return {
        'type': 'realtime',
        'model': MODELS['openai'],
        'instructions': instructions,
        'tools': [{'type': 'function', **tool}],
        'audio': {
            'input': {
                'turn_detection': {'type': 'semantic_vad', 'eagerness': 'low'},
                'transcription': {'model': 'gpt-4o-mini-transcribe'},
            },
            'output': {'voice': 'marin'},
        },
    }


def gemini_setup(instructions, tool):
    return {
        'model': 'models/' + MODELS['gemini'],
        'generationConfig': {'responseModalities': ['AUDIO']},
        'systemInstruction': {'parts': [{'text': instructions}]},
        'tools': [{'functionDeclarations': [{
            'name': tool['name'],
            'description': tool['description'],
            'parametersJsonSchema': tool['parameters'],
            'behavior': 'BLOCKING',
        }]}],
        'inputAudioTranscription': {},
        'outputAudioTranscription': {},
        'realtimeInputConfig': {'automaticActivityDetection': {'silenceDurationMs': 1100}},
        'sessionResumption': {},
    }


async def create_session(provider, key, instructions, tool):
    model = MODELS[provider]
    result = {'model': model}
    if provider == 'openai':
        url = 'https://api.openai.com/v1/realtime/client_secrets'
        headers = {'Authorization': 'Bearer ' + key}
        payload = {
            'expires_after': {'anchor': 'created_at', 'seconds': 60},
            'session': openai_session(instructions, tool),
        }
        field = 'value'
    else:
        url = 'https://generativelanguage.googleapis.com/v1beta/auth_tokens'
        headers = {'x-goog-api-key': key}
        setup = gemini_setup(instructions, tool)
        result['setup'] = setup
        payload = {'uses': 1, 'bidiGenerateContentSetup': {'model': setup['model']}}
        field = 'name'

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            token = response.json()[field]
            if not isinstance(token, str) or not token or key in token:
                raise ValueError
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise ValueError(f'Could not start {model}. Check your API key, model access and quota.') from None
    return {**result, 'token': token}
