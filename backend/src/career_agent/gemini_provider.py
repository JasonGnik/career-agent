"""Gemini Developer API with local function calls and workspace spending caps."""
from types import SimpleNamespace
from urllib.parse import quote

import httpx

from .providers import PaidProvider, forces_tool
from .store import ident


def model_url(model):
    return 'https://generativelanguage.googleapis.com/v1beta/models/' + quote(model, safe='')


class GeminiProvider(PaidProvider):
    name = 'gemini'

    def configure(self, config, model, model_key):
        self.model = config['CAREER_GEMINI_MODEL']
        self.turn_parts = {}
        self.function_calls = {}

    def request(self, messages, tools, system, stage, search_uses, meta):
        if search_uses or any(tool.get('type', 'custom') != 'custom' for tool in tools):
            raise ValueError('Server-side search tools require the Anthropic provider.')
        contents = []
        call_names = {}
        for message in messages:
            content = message['content']
            role = 'model' if message['role'] == 'assistant' else 'user'
            if isinstance(content, str):
                contents.append(dict(role=role, parts=[dict(text=content)]))
                continue
            parts = []
            for block in content:
                match block['type']:
                    case 'text':
                        parts.append(dict(text=block['text']))
                    case 'tool_use':
                        call_id = block['id']
                        call_names[call_id] = block['name']
                        parts.append(dict(functionCall=dict(name=block['name'], args=block['input'])))
                    case 'tool_result':
                        call_id = block['tool_use_id']
                        result = dict(name=call_names[call_id], response={
                            'error' if block.get('is_error') else 'output': block['content'],
                        })
                        upstream_id = self.function_calls.get(call_id)
                        if upstream_id:
                            result['id'] = upstream_id
                        parts.append(dict(functionResponse=result))
                    case _:
                        raise ValueError('Unsupported Gemini message type.')
            if role == 'model':
                first_call = next((block['id'] for block in content if block['type'] == 'tool_use'), None)
                parts = self.turn_parts.get(first_call, parts)
            contents.append(dict(role=role, parts=parts))
        instructions = [dict(text=system)] if isinstance(system, str) else [dict(text=part['text']) for part in system]
        args = dict(contents=contents, systemInstruction=dict(parts=instructions))
        if tools:
            args['tools'] = [dict(functionDeclarations=[
                dict(name=tool['name'], description=tool.get('description', ''), parametersJsonSchema=tool['input_schema'])
                for tool in tools
            ])]
            if forces_tool(stage):
                args['toolConfig'] = dict(functionCallingConfig=dict(mode='ANY', allowedFunctionNames=[tools[0]['name']]))
        return args, False

    def post(self, method, args):
        response = httpx.post(model_url(self.model) + ':' + method, headers={'x-goog-api-key': self.api_key},
                              json=args, timeout=90)
        response.raise_for_status()
        return response

    def count_tokens(self, args):
        request = dict(args, model=f'models/{self.model}')
        return self.post('countTokens', {'generateContentRequest': request}).json()['totalTokens']

    def send(self, args, max_output):
        response = self.post('generateContent', dict(args, generationConfig=dict(maxOutputTokens=max_output,
                                                                                 candidateCount=1)))
        data = response.json()
        raw_usage = data['usageMetadata']
        output = raw_usage.get('candidatesTokenCount', 0)
        thoughts = raw_usage.get('thoughtsTokenCount', 0)
        if any(type(value) is not int or value < 0 for value in (output, thoughts)):
            raise ValueError('Invalid Gemini token usage')
        usage = SimpleNamespace(input_tokens=raw_usage['promptTokenCount'], output_tokens=output + thoughts)
        blocks = []
        reason = 'end_turn'
        candidate = next(iter(data.get('candidates', [])), {})
        finish = candidate.get('finishReason')
        if finish == 'MAX_TOKENS':
            reason = 'max_tokens'
        elif finish == 'STOP':
            parts = candidate.get('content', {}).get('parts', [])
            allowed = {declaration['name'] for tool in args.get('tools', [])
                       for declaration in tool['functionDeclarations']}
            for part in parts:
                if call := part.get('functionCall'):
                    name, params = call['name'], call.get('args', {})
                    if name not in allowed or not isinstance(params, dict):
                        raise ValueError('Unexpected Gemini function call')
                    call_id = ident()
                    self.turn_parts[call_id] = parts
                    self.function_calls[call_id] = call.get('id')
                    blocks.append(dict(type='tool_use', id=call_id, name=name, input=params))
                    reason = 'tool_use'
                elif part.get('text') and not part.get('thought'):
                    blocks.append(dict(type='text', text=part['text']))
        return blocks, reason, usage, data.get('responseId'), response.headers.get('x-request-id')
