# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio
import base64
import io
import json
from pathlib import PurePath

from pypdf.errors import PyPdfError

from app.services.pdf_navigation import PAGE_RESULT_BYTES, PAGE_VIEW_PIXELS, read_pdf_page, render_pdf_page, search_pdf, text_slice
from app.services.pdf_navigation import _reader as _pdf_reader
from app.services.room_attachments import PDF, Attachments
from app.services.slide_reader import TEXT_BUDGET, read_pages, saw_pages, saw_text
from app.skills.base import Skill


MULTI_VIEW_PIXELS = 1280
MAX_VIEW_PAGES = 8


class ReadChatAttachmentSkill(Skill):
    name = 'read_chat_attachment'
    read_only = True
    description = (
        'Navigates a document shared in this conversation or attached to the active project. '
        'Search by meaning with a question or a short description of what you need (an exact term works too), then read from the returned page or offset. '
        'For PDFs, pass a page number and optionally continue that page using next_offset. '
        'For other files, omit page and start with an offset, or omit offset to start at the beginning. '
        'A PDF search with index_complete=false can be repeated to continue indexing. '
        'Returns bounded excerpts and coverage. '
        'To read a slide deck or a scan completely, pass slides=true: every page comes back as full text, including '
        'the formulas, tables, worked examples and figures that exist only as pictures, up to 60 pages per call; '
        'continue from next_page until it is null. Always use it before teaching from a deck or writing a note from it. '
        'To see a page as it looks (a scan, a form, a chart, a layout question), pass view=true with a page '
        'number: you get a picture of that page (Word, Excel and PowerPoint files are rendered when the '
        'sandbox is available). Add pages=8 to see up to eight consecutive pages at once. '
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
        'slides': {'type': 'boolean', 'description': 'Read whole pages as text, pictures included, from page (default 1) on.'},
        'layout': {'type': 'boolean', 'description': 'PDF, with page: read from that page by layout, tables as Markdown.'},
        'ocr': {'type': 'boolean', 'description': 'With layout: recognise text on scanned pages.'},
    }, 'required': ['id'], 'additionalProperties': False}

    def available(self, context):
        return bool(context.coordination and context.room_id and context.run_id and context.task_role == 'interactive')

    async def execute(self, args, context):
        if args.get('view') and not args.get('slides'):
            return await self._view(args, context)
        if args.get('layout'):
            return await self._layout(args, context)
        if args.get('slides'):
            return await self._slides(args, context)
        # A place to read from is exact, so it wins over a search sent along with it.
        searching = 'query' in args and 'page' not in args and 'offset' not in args
        attachments = Attachments(context.coordination)
        offset = args.get('offset', 0)
        source = await attachments.shared_document(context, args['id'], None if searching else offset)
        if source is None:
            return json.dumps({'status': 'unavailable', 'message': 'Document is unavailable in this turn.'})
        name, mime, blob, extracted, characters = source
        if mime != PDF:
            if 'page' in args:
                return json.dumps({'status': 'invalid_arguments', 'message': 'Use an offset for this document.'})
            if searching:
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
        if not searching and result.get('status') in ('ok', 'partial_text') and result.get('text') is not None:
            self._saw(context, args['id'], name, mime, result, offset)
        return json.dumps({**result, 'name': name, 'authority': 'quoted_attachment_not_owner_assertion'},
                          ensure_ascii=False)

    @staticmethod
    def _saw(context, identity, name, mime, result, offset):
        if mime == PDF:
            # A page with no extractable text is a picture; reading its text shows nothing of it.
            if offset == 0 and result.get('next_offset') is None and result['text'].strip():
                saw_pages(context, identity, name, result['total_pages'], [result['page']])
        else:
            saw_text(context, identity, name, offset, offset + len(result['text']), result['text_characters'],
                     'not_in_this_text' in result)

    async def _slides(self, args, context):
        first = args.get('page', 1)
        read = await read_pages(context, args['id'], first, convert=self._as_pdf)
        if 'problem' in read:
            return json.dumps({'status': 'unavailable', 'message': read['problem'],
                               **({'total_pages': read['total']} if 'total' in read else {})})
        given, size, missing, following = [], 0, [], None
        for number, text in sorted(read['pages'].items()):
            if text is None:
                missing.append(number)
                continue
            if given and size + len(text) > TEXT_BUDGET:
                following = number
                break
            given.append((number, text))
            size += len(text)
        last = following - 1 if following else max(read['pages'])
        missing = [n for n in missing if n <= last]
        saw_pages(context, args['id'], read['name'], read['total'], [n for n, _ in given])
        return json.dumps({'status': 'ok' if not missing else 'partial', 'name': read['name'],
            'total_pages': read['total'], 'next_page': last + 1 if last < read['total'] else None,
            **({'could_not_read': missing, 'hint': 'Look at these with view=true.'} if missing else {}),
            'text': '\n\n'.join(f'[Page {n}]\n{t}' for n, t in given),
            'authority': 'quoted_attachment_not_owner_assertion'}, ensure_ascii=False)

    async def whole(self, context, identity, first=1, last=None):
        """Every page from first to last as text, for a check that must see what the agent saw. [] when incomplete."""
        out = []
        while True:
            read = await read_pages(context, identity, first, last, convert=self._as_pdf)
            if 'problem' in read or None in read['pages'].values():
                return []
            out += [f'[Page {n}]\n{text}' for n, text in sorted(read['pages'].items())]
            first = max(read['pages']) + 1
            if first > min(last or read['total'], read['total']):
                return out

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
        saw_pages(context, args['id'], name, total, range(page, last + 1))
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
        policy = getattr(context, 'effective_policy', None)
        if policy is None or policy.spec.vision:  # a model without sight is sent a line of text instead
            saw_pages(context, args['id'], name, total, [number for number, _ in images])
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
        from app.services.document_render import office_pdf
        return await office_pdf(blob, suffix)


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
            'the whole document: read it with slides=true until next_page is null before you '
            'teach from it, write a note from it, or say you read it.')
    return result
