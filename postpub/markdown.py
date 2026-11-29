"""Small Markdown extensions; code spans and escaped markers remain literal."""
from markdown_it import MarkdownIt
from markdown_it.rules_inline.state_inline import Delimiter
from telethon import types
from telethon.extensions.html import HTMLToTelegramParser
from telethon.helpers import add_surrogate, del_surrogate, strip_text


def paired_marker(state, silent):
    marker = state.src[state.pos]
    if silent or marker not in '+|':
        return False
    scanned = state.scanDelims(state.pos, True)
    if scanned.length < 2:
        return False
    token = state.push('text', '', 0)
    token.content = marker * scanned.length
    if scanned.length == 2:
        state.delimiters.append(Delimiter(marker=ord(marker), length=0,
            token=len(state.tokens) - 1, end=-1, open=scanned.can_open, close=scanned.can_close))
    state.pos += scanned.length
    return True


def paired_entities(state):
    groups = [state.delimiters] + [m['delimiters'] for m in state.tokens_meta if m and 'delimiters' in m]
    for group in groups:
        for opening in group:
            if opening.marker not in (ord('+'), ord('|')) or opening.end < 0:
                continue
            tag = 'u' if opening.marker == ord('+') else 'tg-spoiler'
            closing = group[opening.end]
            for delimiter, nesting, suffix in ((opening, 1, 'open'), (closing, -1, 'close')):
                token = state.tokens[delimiter.token]
                token.type, token.tag, token.nesting = tag + '_' + suffix, tag, nesting
                token.content = ''


def collapsed_quotes(state):
    tokens = state.tokens
    for index in range(len(tokens) - 3, -1, -1):
        if tokens[index].type != 'blockquote_open' or tokens[index + 1].type != 'paragraph_open':
            continue
        inline = tokens[index + 2]
        first, _, remaining = inline.content.partition('\n')
        if inline.type == 'inline' and first.strip() == '[!COLLAPSE]':
            tokens[index].attrSet('expandable', '')
            if remaining:
                inline.content = remaining
            else:
                del tokens[index + 1:index + 4]


def parser():
    md = MarkdownIt('commonmark', {'html': False}).enable('strikethrough')
    md.inline.add_terminator_char('|')
    md.inline.ruler.before('emphasis', 'telegram_markers', paired_marker)
    md.inline.ruler2.before('emphasis', 'telegram_entities', paired_entities)
    md.core.ruler.after('block', 'collapsed_quotes', collapsed_quotes)
    return md


class EntityParser(HTMLToTelegramParser):
    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == 'tg-spoiler' and tag not in self._building_entities:
            self._building_entities[tag] = types.MessageEntitySpoiler(offset=len(self.text), length=0)


def parse_entities(rendered):
    result = EntityParser()
    result.feed(add_surrogate(rendered))
    text = strip_text(result.text, result.entities)
    result.entities.reverse()
    result.entities.sort(key=lambda entity: entity.offset)
    return del_surrogate(text), tuple(result.entities)
