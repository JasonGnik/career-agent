"""Local inspectable traces: public model output, never hidden reasoning or credentials."""
import json
import re


def redact(value):
    if isinstance(value, dict):
        if value.get('type') in ('thinking', 'redacted_thinking'):
            return {'type': value['type'], 'content': '[not recorded]'}
        return {k: '[redacted]' if re.search(r'api[_-]?key|authorization|password|secret|access_token|refresh_token', k, re.I)
                else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        # Agent messages and tool results often embed JSON as a string.
        if value.lstrip().startswith(('{', '[')):
            try:
                return json.dumps(redact(json.loads(value)), ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        value = re.sub(r'\b(?:sk-ant-|sk-proj-|[a-z]{4}-(?:dev-|prod-|test-|(?=[A-Za-z0-9_]{24,})))[A-Za-z0-9_-]+', '[redacted]', value)
        return re.sub(r'Bearer\s+[A-Za-z0-9._~+/-]+', 'Bearer [redacted]', value, flags=re.I)
    return value
