"""Ultron's Notion headquarters: one Index page maps every database.

The Index page holds a JSON map of data source IDs. One read orients the
agent; every later read is a direct data source query or a page read as
Markdown, never a walk through the page tree.
"""
import asyncio
import json
import logging
import re
import time

import httpx

from app.services.note_visuals import VisualError, extract, tidy
from app.services.transcript import summary

logger = logging.getLogger(__name__)

API = "https://api.notion.com/v1"
# Page-markdown endpoints require 2026-03-11 or later; data source endpoints accept it too.
# 2026-12-01 is held back on purpose: it returns only titles from queries without filter_properties.
VERSION = "2026-03-11"
# This version still defaults to the deprecated v1 syntax, so every markdown request names v2.
MARKDOWN = {"markdown_version": "v2"}
MAP_TTL = 600
PROTOCOL_HEADING = "Filing protocol"
PLAYBOOK_TITLE = "Study Note Playbook"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # Notion's single-request upload limit
DATABASES = ("terms", "courses", "instructors", "lectures", "materials", "left_for_you",
             "journal", "observations", "open_loops", "inbox", "transcript")
_JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)
_PAGE_LINK = re.compile(r"https?://[^\s\"')>]*?([0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12})(?=[?#\"')>\s]|$)")
# Notion serves its own files through signed links; written back into a page, they die within the hour.
_SIGNED_LINK = re.compile(r"https?://[^\s\"')>]*[?&]X-Amz-Signature=[^\s\"')>]*", re.I)
KEPT_FILE = "notion-file:kept-on-page"
# Blocks that cannot hold a visual, or are pages of their own.
_CLOSED_BLOCKS = {"table", "child_page", "child_database", "synced_block", "transcription", "meeting_notes"}


class NotionHQError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_code(code):
    return "".join((code or "").upper().split())


def plain(value):
    """Flatten one Notion property value into a plain JSON value."""
    kind = value.get("type")
    data = value.get(kind)
    if kind in ("title", "rich_text"):
        return "".join(part.get("plain_text", "") for part in data or [])
    if kind in ("select", "status"):
        return data["name"] if data else None
    if kind == "multi_select":
        return [option["name"] for option in data or []]
    if kind == "date":
        return data["start"] if data else None
    if kind == "relation":
        return [item["id"] for item in data or []]
    if kind == "files":
        return [item.get("name") for item in data or []]
    if kind in ("number", "url", "email", "checkbox", "phone_number", "created_time", "last_edited_time"):
        return data
    if kind == "rollup":
        return None
    return data


def row(page):
    properties = {name: plain(value) for name, value in page.get("properties", {}).items()}
    title = next((plain(v) for v in page.get("properties", {}).values() if v.get("type") == "title"), "")
    return {"id": page["id"], "url": page.get("url"), "title": title, "edited": page.get("last_edited_time"),
            "properties": {k: v for k, v in properties.items() if v not in (None, "", [])}}


def payload(schema, values):
    """Turn plain values into a Notion property payload, using the data source schema."""
    out, unknown = {}, []
    title = next((name for name, spec in schema.items() if spec.get("type") == "title"), None)
    for name, value in values.items():
        if name == "title" and title:
            name = title
        spec = schema.get(name)
        if spec is None:
            unknown.append(name)
            continue
        kind = spec["type"]
        if value is None:
            out[name] = {kind: None} if kind in ("select", "date", "number", "url", "email") else {kind: []}
        elif kind in ("title", "rich_text"):
            text = str(value)
            out[name] = {kind: [{"type": "text", "text": {"content": text[i:i + 2000]}}
                                for i in range(0, len(text), 2000)] if text else []}
        elif kind == "select":
            out[name] = {"select": {"name": str(value)}}
        elif kind == "multi_select":
            items = value if isinstance(value, list) else [value]
            out[name] = {"multi_select": [{"name": str(item).replace(",", " ")} for item in items]}
        elif kind == "date":
            out[name] = {"date": {"start": str(value)}}
        elif kind == "number":
            out[name] = {"number": value}
        elif kind == "relation":
            items = value if isinstance(value, list) else [value]
            out[name] = {"relation": [{"id": item} for item in items]}
        elif kind in ("url", "email", "checkbox"):
            out[name] = {kind: value}
        elif kind == "files":
            out[name] = {"files": value}
        else:
            unknown.append(name)
    return out, unknown


def stale_terms(terms, totals):
    """(term id, right values) for each term row whose stored GPA figures no longer match the transcript."""
    stored = {term["id"]: term["properties"] for term in terms}
    out = []
    for line in totals["terms"]:
        right = {"GPA": line["gpa"], "CGPA": line["cgpa"], "Graded ECTS": line["graded_ects"]}
        if any(stored[line["id"]].get(name) != value for name, value in right.items()):
            out.append((line["id"], right))
    return out


class NotionHQ:
    """Owned by app.state; skills hold a reference. No module-level state."""

    def __init__(self, token_provider, index_page_id="", transport=None):
        self.token_provider = token_provider
        self.index_page_id = index_page_id
        self.transport = transport
        self._map = None
        self._map_at = 0.0
        self.protocol = ""
        self.playbook_id = None
        self._playbook = ""
        self._playbook_at = 0.0
        self._upload_limit = None
        self._schemas = {}
        self._lock = asyncio.Lock()

    async def _request(self, method, path, body=None, params=None, files=None):
        token = await self.token_provider.get()
        if not token:
            raise NotionHQError("not_connected", "Notion is not connected; the owner must connect it in Settings.")
        headers = {"Authorization": f"Bearer {token}", "Notion-Version": VERSION}
        writes = method in ("PATCH", "DELETE") or path == "/pages"
        unknown = NotionHQError("unknown_outcome", "Notion did not confirm this write, so it may already be there. "
                                "Check with hq_list or hq_read before trying again; do not repeat it blindly.")
        async with httpx.AsyncClient(timeout=90 if writes or files else 30, trust_env=False,
                                     transport=self.transport) as client:
            for attempt in range(3):
                try:
                    response = await client.request(method, f"{API}{path}", json=body, params=params, files=files,
                                                    headers=headers)
                except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                    raise NotionHQError("unreachable", "Notion could not be reached; nothing was sent.") from error
                except httpx.HTTPError as error:
                    raise (unknown if writes else NotionHQError(
                        "unreachable", "Notion did not answer; try again later.")) from error
                if response.status_code == 429 and attempt < 2:
                    await asyncio.sleep(min(float(response.headers.get("Retry-After", 1)), 5))
                    continue
                break
        if writes and response.status_code in (500, 502, 504):
            raise unknown
        if response.status_code >= 400:
            try:
                error = response.json()
            except ValueError:
                error = {}
            raise NotionHQError(error.get("code", f"http_{response.status_code}"),
                                error.get("message", response.text[:300]))
        return response.json()

    # --- map -------------------------------------------------------------

    async def map(self, refresh=False):
        async with self._lock:
            if self._map and not refresh and time.monotonic() - self._map_at < MAP_TTL:
                return self._map
            page_id = self.index_page_id or await self._discover_index()
            text = (await self.markdown(page_id))[0]
            parsed = self._parse_index(text)
            if parsed is None:
                raise NotionHQError("index_unreadable", "The HQ Index page has no readable JSON map.")
            self.index_page_id = page_id
            self._map, self._map_at = parsed, time.monotonic()
            self.protocol = self._section(text, PROTOCOL_HEADING)
            self.playbook_id = self._linked_page(text, PLAYBOOK_TITLE)
            return parsed

    async def playbook(self):
        """The owner-approved study note standard, or "" when it cannot be read right now."""
        await self.map()
        if self.playbook_id and not (self._playbook and time.monotonic() - self._playbook_at < MAP_TTL):
            try:
                self._playbook, self._playbook_at = (await self.markdown(self.playbook_id))[0], time.monotonic()
            except NotionHQError as error:
                logger.warning("hq_playbook_unavailable", extra={"code": error.code})
        return self._playbook

    @staticmethod
    def _linked_page(text, title):
        """ID of the page the Index links on the line that names it."""
        for line in (text or "").splitlines():
            if title.lower() in line.lower() and (found := _PAGE_LINK.search(line)):
                return found.group(1)
        return None

    @staticmethod
    def _section(text, heading):
        """Body of one level-2 section of the Index, so the owner can edit the protocol in Notion."""
        lines, out, inside = (text or "").splitlines(), [], False
        for line in lines:
            if line.startswith("## "):
                if inside:
                    break
                inside = line[3:].strip().lower() == heading.lower()
                continue
            if inside:
                out.append(line)
        return "\n".join(out).strip()

    @staticmethod
    def _parse_index(text):
        for block in _JSON_BLOCK.findall(text or ""):
            try:
                data = json.loads(block)
            except ValueError:
                continue
            databases = data.get("databases", {})
            if all(databases.get(key, {}).get("data_source_id") for key in ("courses", "lectures")):
                return data
        return None

    async def _discover_index(self):
        found = await self._request("POST", "/search", {
            "query": "Index", "filter": {"property": "object", "value": "page"}, "page_size": 20})
        for page in found.get("results", []):
            try:
                if self._parse_index((await self.markdown(page["id"]))[0]):
                    return page["id"]
            except NotionHQError:
                continue
        raise NotionHQError("index_missing", "No HQ Index page is shared with the Notion integration.")

    async def data_source(self, key):
        hq = await self.map()
        try:
            return hq["databases"][key]["data_source_id"]
        except KeyError:
            raise NotionHQError("unknown_database", f"The HQ Index has no '{key}' database.") from None

    async def schema(self, key):
        source = await self.data_source(key)
        if source not in self._schemas:
            data = await self._request("GET", f"/data_sources/{source}")
            self._schemas[source] = data.get("properties", {})
        return self._schemas[source]

    async def owning_database(self, page):
        """The HQ database key a page belongs to, or None when it is outside HQ."""
        parent = page.get("parent", {})
        source = parent.get("data_source_id")
        hq = await self.map()
        for key, ids in hq["databases"].items():
            if source and source.replace("-", "") == ids["data_source_id"].replace("-", ""):
                return key
        return None

    # --- reads -----------------------------------------------------------

    async def query(self, key, filters=(), sorts=None, limit=25, cursor=None):
        body = {"page_size": max(1, min(limit, 100))}
        if filters:
            body["filter"] = filters[0] if len(filters) == 1 else {"and": list(filters)}
        if sorts:
            body["sorts"] = sorts
        if cursor:
            body["start_cursor"] = cursor
        data = await self._request("POST", f"/data_sources/{await self.data_source(key)}/query", body)
        return [row(page) for page in data.get("results", [])], data.get("next_cursor")

    async def every(self, key):
        """All rows of a small database."""
        rows, cursor = await self.query(key, limit=100)
        while cursor:
            more, cursor = await self.query(key, limit=100, cursor=cursor)
            rows += more
        return rows

    async def transcript(self):
        """(rows, terms, GPA summary), or None when this HQ has no Transcript."""
        if "transcript" not in (await self.map())["databases"]:
            return None
        rows, terms = await asyncio.gather(self.every("transcript"), self.every("terms"))
        return rows, terms, summary(rows, terms)

    async def refresh_gpa(self):
        """Write each term's GPA and CGPA where they changed."""
        _, terms, totals = await self.transcript()
        for term, values in stale_terms(terms, totals):
            await self.update(term, "terms", values)

    async def course(self, code):
        rows, _ = await self.query("courses", [{"property": "Code", "rich_text": {"equals": normalize_code(code)}}], limit=5)
        if not rows:
            raise NotionHQError("unknown_course", f"No course with code {normalize_code(code)} in HQ Courses.")
        return rows[0]

    async def page(self, page_id):
        return await self._request("GET", f"/pages/{page_id}")

    async def markdown(self, page_id):
        """Page content as Markdown without its expiring file links, plus whether Notion left blocks out."""
        data = await self._request("GET", f"/pages/{page_id}/markdown", params=MARKDOWN)
        return _SIGNED_LINK.sub(KEPT_FILE, data.get("markdown", "")), bool(data.get("truncated") or data.get("unknown_block_ids"))

    # --- writes ----------------------------------------------------------

    async def create(self, key, values, body=""):
        properties, unknown = payload(await self.schema(key), values)
        request = {"parent": {"type": "data_source_id", "data_source_id": await self.data_source(key)},
                   "properties": properties}
        body, visuals = await self.prepare(body)
        if body.strip():
            # One request, so content Notion rejects leaves no empty row behind.
            request.update(markdown=body.strip(), **MARKDOWN)
        page = await self._request("POST", "/pages", request)
        return row(page), unknown, await self.place(page["id"], visuals)

    async def update(self, page_id, key, values):
        properties, unknown = payload(await self.schema(key), values)
        page = await self._request("PATCH", f"/pages/{page_id}", {"properties": properties}) if properties else await self.page(page_id)
        return row(page), unknown

    @staticmethod
    def check_body(body):
        if _SIGNED_LINK.search(body) or KEPT_FILE in body:
            raise NotionHQError("expiring_link", "This text copies an image or file that Notion keeps on the page; "
                                "writing it back would break it. Append only the new text instead of rewriting the page.")
        try:
            return extract(tidy(body))
        except VisualError as error:
            raise NotionHQError("invalid_visual", f"{error}. Nothing was written; fix it and send the call again.") from None

    async def prepare(self, body):
        """Validate a body and upload its charts and tools before anything is written."""
        body, visuals = self.check_body(body)
        return body, [(v, await self.upload(v.name, v.mime, v.data)) for v in visuals]

    async def place(self, page_id, visuals):
        """Swap each marker paragraph for its uploaded visual. The text is already filed, so report, never raise."""
        if not visuals:
            return []
        waiting, problems = {v.token: (v, file) for v, file in visuals}, []
        try:
            containers = [page_id]
            while containers and waiting:
                parent, cursor, inner = containers.pop(), None, []
                while waiting:
                    params = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
                    data = await self._request("GET", f"/blocks/{parent}/children", params=params)
                    for block in data.get("results", []):
                        text = "".join(p.get("plain_text", "") for p in
                                       (block.get(block["type"]) or {}).get("rich_text") or []).strip()
                        if block["type"] == "paragraph" and text in waiting:
                            await self._swap(parent, block["id"], *waiting.pop(text))
                        elif block.get("has_children") and block["type"] not in _CLOSED_BLOCKS:
                            inner.append(block["id"])
                    cursor = data.get("next_cursor")
                    if not cursor:
                        break
                containers += inner  # the newest container is searched first
        except NotionHQError as error:
            problems.append(f"Placing visuals stopped: {error.message}")
        if waiting or problems:
            problems.append("Read the page with hq_read: paragraphs starting with VISUAL- mark visuals that are missing.")
        return problems

    async def _swap(self, parent, marker, visual, file):
        block = {"type": visual.kind, visual.kind: {
            "type": "file_upload", "file_upload": file["file_upload"],
            "caption": [{"type": "text", "text": {"content": visual.caption}}]}}
        await self._request("PATCH", f"/blocks/{parent}/children", {
            "children": [block], "position": {"type": "after_block", "after_block": {"id": marker}}})
        await self._request("DELETE", f"/blocks/{marker}")

    async def write_body(self, page_id, body, mode):
        """Add to the end of a page or replace it. Returns syntax warnings and visuals left unplaced."""
        body, visuals = await self.prepare(body)
        if mode == "append":
            edit = {"type": "insert_content", "insert_content": {"content": body.strip(), "position": {"type": "end"}}}
        else:
            # Never delete child pages or databases: Notion refuses an edit that would.
            edit = {"type": "replace_content", "replace_content": {"new_str": body, "allow_deleting_content": False}}
        done = await self._request("PATCH", f"/pages/{page_id}/markdown", {**edit, **MARKDOWN})
        warnings = [warning.get("message") or warning.get("code") for warning in done.get("warnings") or []]
        return warnings + await self.place(page_id, visuals)

    async def correct(self, page_id, corrections):
        """Replace exact passages of a page, leaving the rest alone. Returns what was not found."""
        done = await self._request("PATCH", f"/pages/{page_id}/markdown", {
            "type": "update_content", "update_content": {"allow_deleting_content": False, "content_updates": [
                {"old_str": item["old_text"], "new_str": item["new_text"]} for item in corrections]}, **MARKDOWN})
        return [warning.get("message") or warning.get("code") for warning in done.get("warnings") or []]

    async def upload(self, name, mime, data):
        """Send one file to Notion; returns the value that attaches it to a files property."""
        if self._upload_limit is None:
            limits = ((await self._request("GET", "/users/me")).get("bot") or {}).get("workspace_limits") or {}
            self._upload_limit = min(limits.get("max_file_upload_size_in_bytes") or MAX_UPLOAD_BYTES, MAX_UPLOAD_BYTES)
        if len(data) > self._upload_limit:
            raise NotionHQError("file_too_large", f"{name} is {len(data) / 1048576:.1f} MB; this Notion workspace "
                                f"accepts up to {self._upload_limit / 1048576:.0f} MB per file.")
        created = await self._request("POST", "/file_uploads", {})
        await self._request("POST", f"/file_uploads/{created['id']}/send", files={"file": (name, data, mime)})
        return {"type": "file_upload", "file_upload": {"id": created["id"]}, "name": name}
