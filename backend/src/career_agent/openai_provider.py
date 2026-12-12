"""OpenAI Responses API with local tool execution and shared spending caps."""
import json
from types import SimpleNamespace

import httpx

from .providers import PaidProvider, forces_tool


class OpenAIProvider(PaidProvider):
    name = 'openai'

    def configure(self, config, model, model_key):
        # Stage overrides may be Anthropic model IDs. Never send those to OpenAI.
        self.model = config['CAREER_OPENAI_MODEL']

    def request(self, messages, tools, system, stage, search_uses, meta):
        if search_uses or any(t.get('type', 'custom') != 'custom' for t in tools):
            raise ValueError('Server-side search tools require the Anthropic provider.')
        inputs = []
        for message in messages:
            content = message['content']
            if isinstance(content, str):
                inputs.append(message)
                continue
            for block in content:
                if block['type'] == 'tool_use':
                    inputs.append(dict(type='function_call', name=block['name'], call_id=block['id'],
                                       arguments=json.dumps(block['input'])))
                elif block['type'] == 'tool_result':
                    result = block['content']
                    inputs.append(dict(type='function_call_output', call_id=block['tool_use_id'],
                                       output=result if isinstance(result, str) else json.dumps(result)))
                elif block['type'] == 'text':
                    inputs.append(dict(role=message['role'], content=block['text']))
                else:
                    raise ValueError('Unsupported OpenAI message type.')
        functions = [dict(type='function', name=t['name'], description=t.get('description', ''),
                          parameters=t['input_schema'], strict=False) for t in tools]
        args = dict(model=self.model, instructions=system, input=inputs, tools=functions)
        if tools and forces_tool(stage):
            args['tool_choice'] = dict(type='function', name=tools[0]['name'])
        return args, False

    def post(self, path, args):
        response = httpx.post('https://api.openai.com/v1/responses' + path,
                              headers={'Authorization': 'Bearer ' + self.api_key}, json=args, timeout=90)
        response.raise_for_status()
        return response

    def count_tokens(self, args):
        return self.post('/input_tokens', args).json()['input_tokens']

    def send(self, args, max_output):
        response = self.post('', dict(args, max_output_tokens=max_output, store=False, parallel_tool_calls=False))
        data = response.json()
        usage = SimpleNamespace(input_tokens=data['usage']['input_tokens'], output_tokens=data['usage']['output_tokens'])
        blocks = []
        reason = 'end_turn'
        if data['status'] == 'incomplete':
            reason = 'max_tokens'
        elif data['status'] != 'completed':
            raise ValueError('OpenAI response failed')
        else:
            for item in data['output']:
                if item['type'] == 'function_call':
                    call = json.loads(item['arguments'])
                    if not isinstance(call, dict) or item['name'] not in {t['name'] for t in args['tools']}:
                        raise ValueError('Unexpected OpenAI tool call')
                    blocks.append(dict(type='tool_use', id=item['call_id'], name=item['name'], input=call))
                    reason = 'tool_use'
                elif item['type'] == 'message':
                    blocks.extend(dict(type='text', text=b['text']) for b in item['content'] if b['type'] == 'output_text')
        return blocks, reason, usage, data.get('id'), response.headers.get('x-request-id')
