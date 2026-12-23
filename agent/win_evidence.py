"""Compare common review citations with approved text only. Model paths are never opened."""
import re

_FILE = re.compile(r'`([^`\n]{1,300}\.py)(?=`|[:#])|(?<![\w./\\-])([^\s`|,;()\[\]{}*"\']{1,300}\.py)(?=$|[\s`|,;:()#*\]"\'])', re.I)
_LINE = re.compile(r'(?<=\.py)`?(?::\s*|#L)([0-9]{1,9})(?!\d)|'
                   r'(?<![\w.~\-])([0-9]{1,9})\s*(?:행|줄|번째\s*줄)|'
                   r'\bline\s+([0-9]{1,9})(?!\d)', re.I)
_QUOTE = re.compile(r'[\s:*·(,|]*`([^`\n]{1,300})`')
_MAX = 12


def _references(text, paths):
    """A bare number only has a default file when there is one unambiguous target."""
    sole = next(iter(paths)) if len(paths) == 1 else None
    names = [a or b for a, b in _FILE.findall(text)]
    if any(name != sole for name in names) or len(names) != text.lower().count('.py'):
        sole = None
    for line in text.splitlines():
        files = list(_FILE.finditer(line))
        for ref in _LINE.finditer(line):
            prior = next((m for m in reversed(files) if m.end() <= ref.start()), None)
            name = (prior[1] or prior[2]) if prior else sole
            number = int(next(g for g in ref.groups() if g))
            tail = line[ref.end():]
            # In `file.py:3` the first tick after the number closes the path.
            if line[:ref.end()].count('`') % 2 and tail.startswith('`'):
                tail = tail[1:]
            match = _QUOTE.match(tail)
            quote = match[1].strip() if match else ''
            # A keyword such as `return` cannot identify a statement.
            if quote.isidentifier() or quote.endswith('.py'):
                quote = ''
            yield name, number, quote


def _matches(code, quote):
    if code == quote:
        return True
    if code.startswith(('def ', 'async def ', 'class ')) and code.endswith(':'):
        return code[:-1] == quote
    return code.startswith('return ') and code[7:].strip() == quote


def _check(path, number, quote, lines):
    row = dict(path=path, line=number)
    present = False
    hits = []
    for version, n, code in lines:
        # Only full lines or explicit def/return fragments can establish a match.
        if n == number:
            present = True
        if quote and _matches(code, quote):
            hits.append((version,n,code))
    if not present and not hits:
        return dict(row, status='outside')
    if not quote:
        return dict(row, status='lineOnly')
    here = [hit for hit in hits if hit[1] == number]
    candidates = here or hits
    if len(candidates) == 1:
        version, n, code = candidates[0]
        return dict(row, status='match' if here else 'mismatch', actual=n, version=version, source=code)
    return dict(row, status='ambiguous' if hits else 'mismatch')


def annotate(review, spans):
    """Spans contain only (version, original first line, text) sent in this request."""
    locations = []
    index = {}
    for name, number, quote in _references(review['explanation'], spans):
        if len(locations) >= _MAX:
            locations.append(dict(status='limit'))
            break
        if name not in spans:
            locations.append(dict(status='unknown', line=number))
            continue
        if name not in index:
            index[name] = [(version, n, s.strip()) for version, start, text in spans[name]
                           for n, s in enumerate(re.split(r'\r\n?|\n', text), start) if s.strip()]
        locations.append(_check(name, number, quote, index[name]))
    return dict(review, locations=locations) if locations else review
