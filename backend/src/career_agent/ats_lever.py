"""Read successful controls and grouped options from Lever's hosted application form."""
from collections import defaultdict
from html.parser import HTMLParser
from xml.etree.ElementTree import Element

from .ats_schema import FieldType, FormField, Option


class FormHTML(HTMLParser):
    """Small HTML tree retaining text order. Ignore content outside application-form."""
    void = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self):
        super().__init__()
        self.root = Element('root')
        self.stack: list[Element] = []
        self.parents: dict[Element, Element] = {}

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or '' for k, v in attrs}
        if not self.stack and not (tag == 'form' and attrs.get('id') == 'application-form'):
            return
        parent = self.stack[-1] if self.stack else self.root
        node = Element(tag, attrs)
        parent.append(node)
        self.parents[node] = parent
        if tag not in self.void:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.stack:
            node = self.stack[-1]
            if len(node):
                node[-1].tail = (node[-1].tail or '') + data
            else:
                node.text = (node.text or '') + data

    def closest(self, node, predicate):
        while node is not None:
            if predicate(node):
                return node
            node = self.parents.get(node)
        return None


def _text(node: Element | None) -> str:
    return ' '.join(''.join(node.itertext()).split()) if node is not None else ''


def _class(node: Element, name: str) -> bool:
    return name in node.get('class', '').split()


def lever_field(row: dict) -> FormField:
    name, raw = row['name'], row['type']
    types: dict[str, FieldType] = {'text': 'text', 'email': 'email', 'tel': 'phone', 'url': 'url',
        'textarea': 'textarea', 'date': 'date', 'number': 'number', 'file': 'file', 'hidden': 'hidden',
        'select': 'single_select', 'radio': 'single_select', 'checkbox': 'boolean', 'multiple': 'multi_select'}
    kind = types.get(raw, 'unsupported')
    if raw == 'checkbox' and (name.startswith(('cards[', 'surveysResponses[')) or name == 'pronouns'):
        kind = 'multi_select'
    if raw == 'text':
        if name in ('location', 'phone'):
            kind = 'location' if name == 'location' else 'phone'
        elif name.startswith('urls['):
            kind = 'url'
    key = row.get('key') or name or row.get('id') or row['data_qa']
    return FormField(id=key, name=name, control_id=row.get('id', ''), data_qa=row.get('data_qa', ''),
        label=row['label'], raw_type=raw, type=kind, file_upload=kind == 'file', required=row['required'],
        options=row.get('options', []), accept=row.get('accept', ''), section=row.get('section', ''),
        description=row.get('description', ''), placeholder=row.get('placeholder', ''), survey=row.get('survey', False))


def parse_lever_html(html: str) -> list[FormField]:
    tree = FormHTML()
    tree.feed(html)
    tree.close()
    if len(tree.root) != 1:
        raise ValueError('Expected one Lever application form')
    controls: dict[str, list[Element]] = defaultdict(list)
    for node in tree.root.iter():
        if node.tag not in ('input', 'textarea', 'select') or node.get('type') in ('button', 'reset', 'submit', 'image'):
            continue
        key = node.get('name') or node.get('id') or node.get('data-qa') or node.get('data-name')
        if key:
            controls[key].append(node)
    labels = {n.get('for'): n for n in tree.root.iter('label') if n.get('for')}
    elements = {n.get('id'): n for n in tree.root.iter() if n.get('id')}
    fields = []
    for key, nodes in controls.items():
        # A hidden default and visible checkbox together represent one submitted name.
        visible = [n for n in nodes if n.get('type') != 'hidden']
        groups = [visible or nodes]
        if len({n.get('type') for n in visible}) > 1:
            # Lever's custom pronoun text input shares the checkbox group's name.
            groups = [[n for n in visible if n.get('type') == t] for t in dict.fromkeys(n.get('type') for n in visible)]
        for group in groups:
            node = group[0]
            raw = node.get('type', 'text') if node.tag == 'input' else node.tag
            block = tree.closest(node, lambda n: _class(n, 'application-question'))
            title = next((n for n in block.iter() if _class(n, 'application-label')), None) if block is not None else None
            question = next((n for n in title.iter() if _class(n, 'text')), title) if title is not None else None
            associated = labels.get(node.get('id'))
            label = (_text(question) or node.get('aria-label') or _text(associated)
                     or _text(tree.closest(node, lambda n: n.tag == 'label')))
            section = tree.closest(node, lambda n: _class(n, 'section'))
            heading = _text(section.find('h4')) if section is not None else ''
            name = node.get('name', '')
            options = []
            if raw == 'select':
                if 'multiple' in node.attrib:
                    raw = 'multiple'
                options = [Option(value=o.get('value', _text(o)), label=_text(o)) for o in node.iter('option')]
            elif raw in ('radio', 'checkbox'):
                for choice in group:
                    wrap = tree.closest(choice, lambda n: n.tag == 'label')
                    value = choice.get('value', 'on')
                    options.append(Option(value=value, label=_text(wrap) or value))
            field_id = node.get('id') if len(groups) > 1 and raw == 'text' else key
            fields.append(lever_field(dict(key=field_id, name=name, id=node.get('id', ''), data_qa=node.get('data-qa', ''),
                type=raw, accept=node.get('accept', ''), options=options, section=heading,
                placeholder=node.get('placeholder', ''),
                description=' '.join(_text(elements.get(ref)) for ref in node.get('aria-describedby', '').split()).strip(),
                survey=name.startswith(('eeo[', 'surveysResponses[')) or 'demographic' in heading.lower()
                    or key in ('customPronounsOption', 'customPronounsTextField', 'pronouns'),
                required=any('required' in n.attrib for n in group) or
                    (raw != 'hidden' and title is not None and any(_class(n, 'required') for n in title.iter())),
                label=(label or key).rstrip('✱* ').strip())))
    return fields
