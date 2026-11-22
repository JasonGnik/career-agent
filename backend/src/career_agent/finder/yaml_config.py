"""Read Finder's flat YAML mapping of scalars and lists without a runtime dependency.

Supports block/flow lists, comments, quoted strings, and JSON-syntax YAML.
Nested mappings, YAML tags and aliases are outside the criteria schema.
"""
import json
import re

# Tokenize complete quoted values so a comma or # inside one stays literal.
TOKEN = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:''|[^'])*'|[^"',#]+|.''')
KEY = re.compile(r'([a-z][a-z0-9_]*):(?:\s+(.*)|$)')


def scalar(text):
    text = text.strip()
    if text.startswith("'") and text.endswith("'") and len(text) >= 2:
        return text[1:-1].replace("''", "'")
    number = re.fullmatch(r'-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?', text)
    if text.startswith(('"', '[')) or text in ('true', 'false', 'null') or number:
        return json.loads(text)
    if text == '~':
        return None
    if not text or text[0] in "!&*|>{'":
        raise ValueError('Use a plain or quoted criteria value')
    return text


def value(text):
    if not text.startswith('['):
        return scalar(text)
    if not text.endswith(']'):
        raise ValueError('Unclosed criteria list')
    result, item = [], ''
    for token in TOKEN.findall(text[1:-1]):
        if token == ',':
            result.append(scalar(item))
            item = ''
        else:
            item += token
    if item.strip():
        result.append(scalar(item))
    return result


def read_mapping(text):
    if text.lstrip().startswith('{'):
        return json.loads(text)
    result = {}
    list_key = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = ''
        for token in TOKEN.findall(raw):
            if token == '#' and (not line or line[-1].isspace()):
                break
            line += token
        clean = line.strip()
        if not clean or clean == '---':
            continue
        if clean.startswith('- ') and list_key is not None:
            result[list_key].append(scalar(clean[2:]))
            continue
        match = KEY.fullmatch(line.rstrip())
        if not match or match[1] in result:
            raise ValueError(f'Expected a distinct top-level criteria field at line {number}')
        key, raw_value = match.groups()
        list_key = None if raw_value else key
        result[key] = value(raw_value) if raw_value else []
    return result
