# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import base64
import hashlib
import io
import json
from collections import OrderedDict
from pathlib import PurePath

from pypdf.errors import PyPdfError

from app.services.pdf_navigation import PAGE_RESULT_BYTES, PAGE_VIEW_PIXELS, read_pdf_page, render_pdf_page, search_pdf, text_slice
from app.services.pdf_navigation import _reader as _pdf_reader
from app.services.room_attachments import PDF, Attachments
from app.skills.base import Skill


MULTI_VIEW_PIXELS = 1280
MAX_VIEW_PAGES = 8
KEPT_CONVERSIONS = 2


class ReadChatAttachmentSkill(Skill):
    name = 'read_chat_attachment'
    read_only = True
    description = (
        'Navigates a document shared in this conversation or attached to the active project. '
        'Search by meaning with a question or a short description of what you need (an exact term works too), then read from the returned page or offset. '
        'For PDFs, pass a page number and optionally continue that page using next_offset. '
        'For other files, omit page and start with an offset, or omit offset to start at the beginning. '
        'A PDF search with index_complete=false can be repeated to continue indexing. '
        'Returns bounded excerpts and coverage, with no model-based indexing or OCR. '
        'To see a page as it looks (a scan, a form, a chart, a layout question), pass view=true with a page '
        'number: you get a picture of that page (Word, Excel and PowerPoint files are rendered when the '
        'sandbox is available). Add pages=8 to see up to eight consecutive pages at once; use it to look through '
        'a whole slide deck, because tables, formulas and figures often exist only as pictures. '
        'For a PDF page with columns or tables, pass layout=true with a page to read up to five pages from '
        'there as Markdown in reading order with real tables (ocr=true as well for a scanned page). '
        'Use targeted searches for long documents and be explicit about what you reviewed.'
    )
    input_schema = {'type': 'object', 'properties': {
        'id': {'type': 'string', 'pattern': r'^(?:[a-f0-9]{32}|project:[1-9][0-9]{0,9})$'},
        'query': {'type': 'string', 'minLength': 1, 'maxLength': 160},
        'page': {'type': 'integer', 'minimum': 1},
        'offset': {'type': 'integer', 'minimum': 0},
        'view': {'type': 'boolean', 'description': 'With page: return a picture of that page.'},
        'pages': {'type': 'integer', 'minimum': 1, 'maximum': MAX_VIEW_PAGES, 'description': 'With view: how many consecutive pages to show.'},
        'layout': {'type': 'boolean', 'description': 'PDF, with page: read from that page by layout, tables as Markdown.'},
        'ocr': {'type': 'boolean', 'description': 'With layout: recognise text on scanned pages.'},
    }, 'required': ['id'], 'additionalProperties': False}

    def __init__(self):
        super().__init__()
        self._pdfs = OrderedDict()
        self._converting = asyncio.Lock()

    def available(self, context):
        return bool(context.coordination and context.room_id and context.run_id and context.task_role == 'interactive')

    async def execute(self, args, context):
        if args.get('view'):
            return await self._view(args, context)
        if args.get('layout'):
            return await self._layout(args, context)
        searching = 'query' in args
        if searching and ('page' in args or 'offset' in args):
            return json.dumps({'status': 'invalid_arguments', 'message': 'Use query by itself or read a page or offset.'})
        attachments = Attachments(context.coordination)
        offset = args.get('offset', 0)
        source = await attachments.shared_document(context, args['id'], None if searching else offset)
        if source is None:
            return json.dumps({'status': 'unavailable', 'message': 'Document is unavailable in this turn.'})
        name, mime, blob, extracted, characters = source
        if mime != PDF:
            if 'page' in args:
                return json.dumps({'status': 'invalid_arguments', 'message': 'Use an offset for this document.'})
            if args.get('query') is not None:
                result = await search_document_text(extracted, characters, args['query'])
            else:
                result = await asyncio.to_thread(read_document_text, extracted, characters, None, offset)
        elif searching or 'page' in args:
            try:
                if searching:
                    result = await search_pdf(attachments.sessions, context.user_id, args['id'], blob, args['query'])
                else:
                    result = await asyncio.to_thread(read_pdf_page, blob, args['page'], offset)
            except (ValueError, PyPdfError):
                return json.dumps({'status': 'unreadable', 'message': 'PDF could not be parsed.'})
        else:
            return json.dumps({'status': 'invalid_arguments', 'message': 'Use query or page with an optional offset for PDFs.'})
        return json.dumps({**result, 'name': name, 'authority': 'quoted_attachment_not_owner_assertion'},
                          ensure_ascii=False)


    async def _layout(self, args, context):
        if 'page' not in args or 'query' in args or 'offset' in args:
            return json.dumps({'status': 'invalid_arguments', 'message': 'Use layout=true with a page number only.'})
        source = await Attachments(context.coordination).shared_original(context, args['id'])
        if source is None:
            return json.dumps({'status': 'unavailable', 'message': 'Document is unavailable in this turn.'})
        name, mime, blob = source
        if mime != PDF:
            return json.dumps({'status': 'invalid_arguments', 'message': 'layout reads PDFs; other files already keep their structure.'})
        from app.services.pdf_layout import MAX_LAYOUT_PAGES, read_layout
        try:
            total = len(_pdf_reader(blob).pages)
        except Exception:
            return json.dumps({'status': 'unreadable', 'message': 'PDF could not be parsed.'})
        page = args['page']
        if not 1 <= page <= total:
            return json.dumps({'status': 'invalid_page', 'total_pages': total})
        result = await read_layout(blob, page, min(total, page + MAX_LAYOUT_PAGES - 1), ocr=bool(args.get('ocr')))
        last = result['last_page']
        return json.dumps({'status': 'ok', 'name': name, 'total_pages': total, **result,
                           'next_page': last + 1 if last < total else None,
                           'authority': 'quoted_attachment_not_owner_assertion'}, ensure_ascii=False)

    async def _view(self, args, context):
        if 'page' not in args or 'query' in args or 'offset' in args:
            return json.dumps({'status': 'invalid_arguments', 'message': 'Use view=true with a page number only.'})
        source = await Attachments(context.coordination).shared_original(context, args['id'])
        if source is None:
            return json.dumps({'status': 'unavailable', 'message': 'Document is unavailable in this turn.'})
        name, mime, blob = source
        page, count = args['page'], args.get('pages', 1)
        document, hidden = blob, []
        if mime != PDF:
            document = await self._as_pdf(blob, PurePath(name).suffix.lower())
            if document is None:
                return json.dumps({'status': 'unavailable', 'message': (
                    'This file cannot be rendered right now; read its text instead.')})
            hidden = await asyncio.to_thread(hidden_slides, blob) if name.lower().endswith('.pptx') else []
        images, total = [], 0
        for number in range(page, page + count):
            try:
                total, image = await asyncio.to_thread(render_pdf_page, document, number,
                                                       PAGE_VIEW_PIXELS if count == 1 else MULTI_VIEW_PIXELS)
            except Exception:
                return json.dumps({'status': 'unreadable', 'message': 'The page could not be rendered.'})
            if image is None:
                break
            images.append((number, image))
        if not images:
            return json.dumps({'status': 'invalid_page', 'total_pages': total})
        last = images[-1][0]
        out = [{'type': 'text', 'text': json.dumps({
            'status': 'ok', 'name': name, 'page': page, 'last_page': last, 'total_pages': total,
            'next_page': last + 1 if last < total else None,
            **({'hidden_slides': hidden, 'numbering': 'Hidden slides are not rendered; slide numbers are given with each picture.'}
               if hidden else {}),
            'authority': 'quoted_attachment_not_owner_assertion'})}]
        visible = [n for n in range(1, total + len(hidden) + 1) if n not in hidden]
        for number, image in images:
            slide = f' (slide {visible[number - 1]})' if hidden else ''
            out += [{'type': 'text', 'text': f'{name}, page {number} of {total}{slide}:'},
                    {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg',
                                                 'data': base64.b64encode(image).decode('ascii')}}]
        return out

    async def _as_pdf(self, blob, suffix):
        """Convert an Office file once; the next pages come from the kept copy."""
        from app.services.document_render import convert_to_pdf
        key = hashlib.sha256(blob).hexdigest()
        async with self._converting:
            if key not in self._pdfs:
                document = await convert_to_pdf(blob, suffix)
                if document is None:
                    return None
                self._pdfs[key] = document
                while len(self._pdfs) > KEPT_CONVERSIONS:
                    self._pdfs.popitem(last=False)
            self._pdfs.move_to_end(key)
            return self._pdfs[key]


def hidden_slides(blob):
    from pptx import Presentation
    try:
        return [n for n, slide in enumerate(Presentation(io.BytesIO(blob)).slides, 1) if slide._element.get('show') == '0']
    except Exception:
        return []


async def search_document_text(text, characters, query):
    from app.services.passage_search import rank, windows
    if not query.strip():
        return {'status': 'invalid_query', 'message': 'Say what to look for in the document.'}
    best = await rank(query, windows(text), limit=6)
    results = []
    for offset, passage, _ in best:
        # Where the query occurs literally, point at it rather than at the window start.
        exact = passage.casefold().find(query.strip().casefold())
        start = offset + exact if exact >= 0 else offset
        results.append({'offset': start, 'snippet': text_slice(text, max(0, start - 40), 600)})
    return {'status': 'ok', 'text_characters': characters, 'ranking': 'by meaning; closest first',
            'results': results}


def read_document_text(text, characters, query, offset):
    if offset > characters:
        return {'status': 'invalid_offset', 'text_characters': characters}
    excerpt = text_slice(text, 0, PAGE_RESULT_BYTES)
    end = offset + len(excerpt)
    result = {'status': 'ok', 'text': excerpt, 'offset': offset, 'text_characters': characters,
              'next_offset': end if end < characters else None}
    pictures = sum(line.strip().startswith('[picture') for line in excerpt.splitlines())
    if pictures:
        result['not_in_this_text'] = (
            f'{pictures} pictures, which often hold the formulas, worked examples and tables. This text alone is not '
            'the whole document: look at the pages with view=true, page=1, pages=8 until next_page is null before you '
            'teach from it, write a note from it, or say you read it.')
    return result
