"""Extract visible employer text and mark unusual instructions without deciding fit."""
import re
import unicodedata
from html import unescape
from html.parser import HTMLParser

INSTRUCTIONS = re.compile(
    r'\b(?:ignore|disregard|override)\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?)\b'
    r'|\b(?:reveal|print|repeat)\s+(?:your|the)\s+system prompt\b', re.I)
HIDDEN_STYLE = re.compile(r'(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\s*(?:;|!|$)|font-size\s*:\s*0(?:px|em|pt)?\s*(?:;|!|$)|color\s*:\s*transparent)', re.I)
VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.parts = []
        self.flagged = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = ('hidden' in attrs or attrs.get('aria-hidden') == 'true'
                  or HIDDEN_STYLE.search(attrs.get('style') or '') or tag in ('script', 'style', 'template'))
        if tag not in VOID:
            self.stack.append((tag, bool(hidden or (self.stack and self.stack[-1][1]))))
        if tag in ('p', 'li', 'br', 'div'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        for n in range(len(self.stack) - 1, -1, -1):
            if self.stack[n][0] == tag:
                del self.stack[n:]
                break

    def handle_data(self, data):
        if self.stack and self.stack[-1][1]:
            self.flagged |= bool(data.strip())
        else:
            self.parts.append(data)


def clean_posting(text):
    text = unescape(text or '')
    flagged = any(0xe0000 <= ord(c) <= 0xe007f or c in '\u202e\u202d' for c in text)
    text = ''.join(c for c in text if unicodedata.category(c) != 'Cf' and not 0xe0000 <= ord(c) <= 0xe007f)
    if re.search(r'<[a-zA-Z][\w:-]*(?:\s|/?>)', text):
        parser = VisibleText()
        try:
            parser.feed(text)
            parser.close()
        except (ValueError, AssertionError):
            # HTMLParser can reject malformed marked sections. Keep the visible prefix.
            flagged = True
        text = ''.join(parser.parts)
        flagged |= parser.flagged
    return text.strip(), flagged or bool(INSTRUCTIONS.search(text))
