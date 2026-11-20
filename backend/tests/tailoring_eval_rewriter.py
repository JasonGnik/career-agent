"""A repeatable proposal source for measuring the checker on the PR4 fixture grid."""

import re

from career_agent.tailoring_keywords import keyword_hits
from career_agent.tailoring_vocabulary import term_rewrites


def rewrite_bullet(text, keywords):
    """Try one registered wording for a JD term, then try front-loading a cited tool."""
    keywords = {term.casefold() for term in keywords}
    previous = set(keyword_hits(text, keywords))
    for source, target in term_rewrites():
        gains = set(keyword_hits(target, keywords)) - previous
        if not gains:
            continue
        pattern = r'(?<![\w+#])' + re.escape(source) + r'(?![\w+#])'
        candidate = re.sub(pattern, lambda _: target, text, count=1, flags=re.I)
        # The production proposal gate protects every existing JD match. A
        # substitution that would lose one is a poor suggestion in this eval.
        if previous | gains <= set(keyword_hits(candidate, keywords)):
            return candidate[:1].upper() + candidate[1:]

    method = re.fullmatch(r'(.+?) using ([\w+#-]+)\.', text)
    if method and method[2].casefold() in previous:
        action, tool = method.groups()
        return f'Using {tool}, {action[:1].lower()}{action[1:]}.'
    return text


def propose_rewrites(context):
    edits = []
    for row in context['base_lines']:
        if row['editable']:
            updated = rewrite_bullet(row['text'], context['keywords'])
            if updated != row['text']:
                edits.append({'old_index': row['old_index'], 'after': updated})
    return {'edits': edits[:3]}
