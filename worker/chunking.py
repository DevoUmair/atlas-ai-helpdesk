"""Parse documents and split them by heading and paragraph."""
import io
import re

from docx import Document
from docx.table import Table
from pypdf import PdfReader

HEADING = re.compile(r'^(#{1,6}\s+\S.*|\d+(\.\d+)*\.?\s+[A-Z][^.!?]{0,70}|[A-Z][A-Z0-9 &/\-]{3,60})$')


def _docx_lines(document):
    for block in document.iter_inner_content():  # paragraphs and tables, in order
        if isinstance(block, Table):
            for row in block.rows:
                yield ' | '.join(cell.text.strip() for cell in row.cells)
        elif block.style is not None and block.style.name.startswith('Heading'):
            yield f'# {block.text}'
        else:
            yield block.text
            yield ''


def parse(blob: bytes, suffix: str):
    """Return [(page number, text)] with line breaks preserved."""
    if suffix == '.pdf':
        return [(i + 1, page.extract_text() or '') for i, page in enumerate(PdfReader(io.BytesIO(blob)).pages)]
    if suffix == '.docx':
        return [(1, '\n'.join(_docx_lines(Document(io.BytesIO(blob)))))]
    return [(1, blob.decode('utf-8-sig'))]


def _sections(text, section):
    """Yield (heading, body) pairs; the heading carries over from the previous page."""
    body = []
    for line in text.splitlines():
        line = line.strip()
        if HEADING.match(line):
            if any(body):
                yield section, body
            section, body = line.lstrip('# ').strip(), []
        else:
            body.append(line)
    yield section, body


def _split(text, size, overlap):
    pos = 0
    while pos < len(text):
        end = pos + size
        if end < len(text):
            space = text.rfind(' ', pos + size // 2, end)
            end = space if space > 0 else end
        yield text[pos:end].strip()
        if end >= len(text):
            break
        pos = max(end - overlap, pos + 1)


def chunk_pages(pages, size=1200, overlap=180):
    """Return [(page, section, content)]. A chunk never crosses a heading or a page."""
    parts, section = [], ''
    for page, text in pages:
        for section, lines in _sections(text, section):
            body = re.sub(r'[ \t]+', ' ', '\n'.join(lines)).strip()
            if body:
                parts.extend((page, section, piece) for piece in _split(body, size, overlap) if piece)
    return parts
