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

logger = logging.getLogger(__name__)

API = "https://api.notion.com/v1"
# Page-markdown endpoints require 2026-03-11 or later; data source endpoints accept it too.
VERSION = "2026-03-11"
MAP_TTL = 600
PROTOCOL_HEADING = "Filing protocol"
DATABASES = ("terms", "courses", "instructors", "lectures", "materials", "left_for_you",
             "journal", "observations", "open_loops", "inbox")
_JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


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
        else:
            unknown.append(name)
    return out, unknown


class NotionHQ:
    """Owned by app.state; skills hold a reference. No module-level state."""

    def __init__(self, token_provider, index_page_id="", transport=None):
        self.token_provider = token_provider
        self.index_page_id = index_page_id
        self.transport = transport
        self._map = None
        self._map_at = 0.0
        self.protocol = ""
        self._schemas = {}
        self._lock = asyncio.Lock()

    async def _request(self, method, path, body=None, params=None):
        token = await self.token_provider.get()
        if not token:
            raise NotionHQError("not_connected", "Notion is not connected; the owner must connect it in Settings.")
        headers = {"Authorization": f"Bearer {token}", "Notion-Version": VERSION}
        async with httpx.AsyncClient(timeout=30, trust_env=False, transport=self.transport) as client:
            for attempt in range(3):
                response = await client.request(method, f"{API}{path}", json=body, params=params, headers=headers)
                if response.status_code == 429 and attempt < 2:
                    await asyncio.sleep(min(float(response.headers.get("Retry-After", 1)), 5))
                    continue
                break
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
            return parsed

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

    async def course(self, code):
        rows, _ = await self.query("courses", [{"property": "Code", "rich_text": {"equals": normalize_code(code)}}], limit=5)
        if not rows:
            raise NotionHQError("unknown_course", f"No course with code {normalize_code(code)} in HQ Courses.")
        return rows[0]

    async def page(self, page_id):
        return await self._request("GET", f"/pages/{page_id}")

    async def markdown(self, page_id):
        """Page content as Markdown, plus whether Notion left blocks out."""
        data = await self._request("GET", f"/pages/{page_id}/markdown")
        return data.get("markdown", ""), bool(data.get("truncated") or data.get("unknown_block_ids"))

    # --- writes ----------------------------------------------------------

    async def create(self, key, values, body=""):
        properties, unknown = payload(await self.schema(key), values)
        page = await self._request("POST", "/pages", {
            "parent": {"type": "data_source_id", "data_source_id": await self.data_source(key)},
            "properties": properties})
        if body.strip():
            await self.write_body(page["id"], body, "replace")
        return row(page), unknown

    async def update(self, page_id, key, values):
        properties, unknown = payload(await self.schema(key), values)
        page = await self._request("PATCH", f"/pages/{page_id}", {"properties": properties}) if properties else await self.page(page_id)
        return row(page), unknown

    async def write_body(self, page_id, body, mode):
        if mode == "append":
            existing, partial = await self.markdown(page_id)
            if partial:
                raise NotionHQError("page_too_large", "Notion returned this page partially; appending would rewrite it "
                                    "from an incomplete copy. Create a new row instead.")
            existing = existing.rstrip()
            body = f"{existing}\n\n{body.strip()}" if existing else body.strip()
        # Never delete child pages or databases: Notion refuses an edit that would.
        await self._request("PATCH", f"/pages/{page_id}/markdown", {
            "type": "replace_content", "replace_content": {"new_str": body, "allow_deleting_content": False}})
