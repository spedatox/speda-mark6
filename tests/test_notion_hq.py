import json
from types import SimpleNamespace

import httpx
import pytest

from app.services.notion_hq import NotionHQ, NotionHQError, payload
from app.skills.notion_hq import hq_skills

INDEX = "11111111-1111-1111-1111-111111111111"
DS = {key: f"ds-{key}" for key in ("terms", "courses", "instructors", "lectures", "materials", "left_for_you",
                                   "journal", "observations", "open_loops", "inbox")}
SCHEMAS = {
    "courses": {"Name": "title", "Code": "rich_text", "Status": "select", "Summary": "rich_text",
                "Instructor": "relation", "Term": "relation", "Lectures": "relation", "Materials": "relation"},
    "lectures": {"Title": "title", "Course": "relation", "Date": "date", "Week": "number", "Topics": "multi_select",
                 "State": "select", "Author": "select", "Summary": "rich_text"},
    "materials": {"Title": "title", "Course": "relation", "Kind": "select", "Link": "url", "Author": "select",
                  "Summary": "rich_text"},
    "journal": {"Title": "title", "Date": "date", "Kind": "select", "Course": "relation", "Summary": "rich_text"},
    "instructors": {"Name": "title", "Teaching Style": "rich_text", "Exam Style": "rich_text"},
    "terms": {"Name": "title", "Status": "select", "Start": "date"},
    "left_for_you": {"Title": "title", "Course": "relation", "Kind": "select", "Due": "date", "Status": "select",
                     "Summary": "rich_text"},
    "open_loops": {"Title": "title", "Course": "relation", "Due": "date", "Status": "select", "Next Step": "rich_text"},
    "inbox": {"Title": "title", "Link": "url", "Course": "relation", "Status": "select", "Note": "rich_text"},
    "observations": {"Title": "title", "Area": "select", "Evidence": "rich_text", "Status": "select",
                     "Last Confirmed": "date", "Course": "relation"},
}
INDEX_MD = "The map.\n## Map\n```json\n" + json.dumps({"version": 1, "databases": {
    key: {"database_id": f"db-{key}", "data_source_id": source} for key, source in DS.items()}}) + "\n```\n" + (
    "## Filing protocol\n\nFile every turn unasked.\n\n1. **Courses**: rewrite the summary.\n\n## New term\n\n1. Add it.\n")


def text(value):
    return [{"type": "text", "plain_text": value, "text": {"content": value}}]


def notion_value(kind, value):
    if kind in ("title", "rich_text"):
        return {"type": kind, kind: text(value)}
    if kind == "select":
        return {"type": kind, kind: {"name": value}}
    if kind == "relation":
        return {"type": kind, kind: [{"id": item} for item in value]}
    if kind == "date":
        return {"type": kind, kind: {"start": value}}
    return {"type": kind, kind: value}


class FakeNotion:
    """Just enough of the Notion REST API for HQ: pages, markdown, data source query."""

    def __init__(self):
        self.pages, self.markdown, self.calls = {}, {INDEX: (INDEX_MD, False)}, []
        self.add("courses", "course-243", Name="General Accounting", Code="MIS243", Status="Active",
                 Instructor=["inst-1"], Lectures=[], Materials=[])
        self.add("instructors", "inst-1", Name="Dr. Bozkurt")
        self.add("terms", "term-1", Name="2026-27 Fall", Status="Current")
        self.pages["outside"] = {"id": "outside", "parent": {"type": "page_id", "page_id": "x"}, "properties": {}}

    def add(self, key, page_id, **values):
        schema = SCHEMAS[key]
        self.pages[page_id] = {"id": page_id, "url": f"https://notion.so/{page_id}",
                               "parent": {"type": "data_source_id", "data_source_id": DS[key]},
                               "properties": {k: notion_value(schema[k], v) for k, v in values.items()}}
        self.markdown.setdefault(page_id, ("", False))

    def key_of(self, source):
        return next(k for k, v in DS.items() if v == source)

    def matches(self, page, condition):
        if "and" in condition:
            return all(self.matches(page, c) for c in condition["and"])
        value = page["properties"].get(condition.get("property"), {})
        if "select" in condition:
            return (value.get("select") or {}).get("name") == condition["select"]["equals"]
        if "rich_text" in condition:
            return "".join(p["plain_text"] for p in value.get("rich_text", [])) == condition["rich_text"]["equals"]
        if "relation" in condition:
            return condition["relation"]["contains"] in [i["id"] for i in value.get("relation", [])]
        if "date" in condition:
            return (value.get("date") or {}).get("start") == condition["date"].get("equals",
                                                                                     (value.get("date") or {}).get("start"))
        return True

    def handler(self, request):
        body = json.loads(request.content) if request.content else None
        path = request.url.path.removeprefix("/v1")
        self.calls.append((request.method, path, body))
        assert request.headers["Notion-Version"] >= "2026-03-11"
        parts = path.strip("/").split("/")
        if parts[0] == "search":
            return httpx.Response(200, json={"results": [{"id": "noise"}, {"id": INDEX}]})
        if parts[0] == "data_sources" and len(parts) == 2:
            key = self.key_of(parts[1])
            return httpx.Response(200, json={"properties": {n: {"type": t} for n, t in SCHEMAS[key].items()}})
        if parts[0] == "data_sources" and parts[2] == "query":
            rows = [p for p in self.pages.values() if p["parent"].get("data_source_id") == parts[1]
                    and (not body.get("filter") or self.matches(p, body["filter"]))]
            return httpx.Response(200, json={"results": rows[:body["page_size"]], "next_cursor": None})
        if parts == ["pages"] and request.method == "POST":
            page_id = f"new-{len(self.pages)}"
            self.pages[page_id] = {"id": page_id, "url": f"https://notion.so/{page_id}", "parent": body["parent"],
                                   "properties": body["properties"]}
            for value in body["properties"].values():
                value["type"] = next(iter(value))
                if value["type"] in ("title", "rich_text"):
                    for part in value[value["type"]]:
                        part["plain_text"] = part["text"]["content"]
            self.markdown[page_id] = ("", False)
            return httpx.Response(200, json=self.pages[page_id])
        if parts[0] == "pages" and len(parts) == 3:
            if parts[1] not in self.markdown:
                return httpx.Response(404, json={"code": "object_not_found", "message": "Not shared."})
            if request.method == "GET":
                md, truncated = self.markdown[parts[1]]
                return httpx.Response(200, json={"markdown": md, "truncated": truncated})
            self.markdown[parts[1]] = (body["replace_content"]["new_str"], False)
            assert body["replace_content"]["allow_deleting_content"] is False
            return httpx.Response(200, json={})
        if parts[0] == "pages" and len(parts) == 2:
            page = self.pages.get(parts[1])
            if page is None:
                return httpx.Response(404, json={"code": "object_not_found", "message": "Not shared."})
            if request.method == "PATCH":
                page["properties"].update({k: {**v, "type": next(iter(v))} for k, v in body["properties"].items()})
            return httpx.Response(200, json=page)
        raise AssertionError(f"unexpected {request.method} {path}")


class Token:
    def __init__(self, value="token"):
        self.value = value

    async def get(self):
        return self.value


@pytest.fixture
def notion():
    return FakeNotion()


@pytest.fixture
def tools(notion):
    hq = NotionHQ(Token(), INDEX, transport=httpx.MockTransport(notion.handler))
    return {skill.name: skill for skill in hq_skills(hq)}


def owner(user_id=1):
    return SimpleNamespace(user_id=user_id, timezone="Europe/Istanbul", agent_id="ultron")


async def call(tools, name, args, context=None):
    return json.loads(await tools[name].execute(args, context or owner()))


def test_payload_maps_plain_values_onto_the_schema():
    schema = {"Title": {"type": "title"}, "Topics": {"type": "multi_select"}, "Week": {"type": "number"},
              "Date": {"type": "date"}, "Course": {"type": "relation"}}
    out, unknown = payload(schema, {"title": "x" * 2500, "Topics": ["a,b"], "Week": 3, "Date": "2026-12-11",
                                    "Course": ["c1"], "Nope": 1})
    assert [len(part["text"]["content"]) for part in out["Title"]["title"]] == [2000, 500]
    assert out["Topics"] == {"multi_select": [{"name": "a b"}]}
    assert out["Week"] == {"number": 3} and out["Date"] == {"date": {"start": "2026-12-11"}}
    assert out["Course"] == {"relation": [{"id": "c1"}]} and unknown == ["Nope"]


async def test_index_is_read_once_and_cached(notion, tools):
    await call(tools, "hq_list", {"database": "lectures"})
    await call(tools, "hq_list", {"database": "materials"})
    assert sum(1 for method, path, _ in notion.calls if path == f"/pages/{INDEX}/markdown") == 1


async def test_index_is_discovered_through_search_when_not_configured(notion):
    hq = NotionHQ(Token(), "", transport=httpx.MockTransport(notion.handler))
    assert (await hq.map())["databases"]["lectures"]["data_source_id"] == "ds-lectures"
    assert hq.index_page_id == INDEX


async def test_overview_returns_term_courses_and_instructor_names(notion, tools):
    notion.add("observations", "obs-1", Title="Prefers one topic at a time", Status="Active", Area="Habit")
    notion.add("observations", "obs-2", Title="Old claim", Status="Resolved", Area="Habit")
    result = await call(tools, "hq_overview", {})
    assert result["status"] == "ok"
    assert result["filing_protocol"] == "File every turn unasked.\n\n1. **Courses**: rewrite the summary."
    assert [o["title"] for o in result["observations"]] == ["Prefers one topic at a time"]
    assert result["term"][0]["title"] == "2026-27 Fall"
    assert result["courses"] == [{"id": "course-243", "code": "MIS243", "name": "General Accounting",
                                  "instructors": ["Dr. Bozkurt"], "summary": None, "lectures": 0, "materials": 0}]


async def test_lecture_is_filed_under_its_course_once(notion, tools):
    args = {"database": "lectures", "title": "Week 5 — Depreciation", "course_code": "mis 243", "date": "2026-12-08",
            "week": 5, "topics": ["Depreciation"], "summary": "Straight-line vs declining balance.",
            "body": "## Depreciation\n\n- Straight-line"}
    created = await call(tools, "hq_create", args)
    assert created["status"] == "created"
    page = notion.pages[created["page"]["id"]]
    assert page["parent"] == {"type": "data_source_id", "data_source_id": "ds-lectures"}
    assert page["properties"]["Course"]["relation"] == [{"id": "course-243"}]
    assert page["properties"]["Author"]["select"] == {"name": "Ultron"}
    assert page["properties"]["State"]["select"] == {"name": "Cleaned"}
    assert notion.markdown[created["page"]["id"]][0].startswith("## Depreciation")

    again = await call(tools, "hq_create", args)
    assert again["status"] == "exists" and again["page"]["id"] == created["page"]["id"]


async def test_create_refuses_fields_the_database_does_not_have(tools):
    result = await call(tools, "hq_create", {"database": "lectures", "title": "x", "area": "Weakness"})
    assert result == {"status": "invalid_arguments", "reason": "lectures has no field for: area."}


async def test_unknown_course_is_reported_not_raised(tools):
    result = await call(tools, "hq_create", {"database": "lectures", "title": "x", "course_code": "XYZ999"})
    assert result["status"] == "error" and result["code"] == "unknown_course"


async def test_journal_entry_defaults_to_today(notion, tools):
    created = await call(tools, "hq_create", {"database": "journal", "title": "Filed notes", "kind": "Session"})
    assert notion.pages[created["page"]["id"]]["properties"]["Date"]["date"]["start"]


async def test_update_appends_and_refuses_pages_outside_hq(notion, tools):
    notion.add("lectures", "lec-1", Title="Week 1", State="Cleaned")
    notion.markdown["lec-1"] = ("Existing notes.", False)
    result = await call(tools, "hq_update", {"page_id": "lec-1", "state": "Studied", "body": "More notes."})
    assert result["status"] == "updated"
    assert notion.pages["lec-1"]["properties"]["State"]["select"] == {"name": "Studied"}
    assert notion.markdown["lec-1"][0] == "Existing notes.\n\nMore notes."

    assert (await call(tools, "hq_update", {"page_id": "outside", "summary": "x"}))["status"] == "refused"


async def test_append_refuses_to_rewrite_a_partially_returned_page(notion, tools):
    notion.add("lectures", "big", Title="Huge")
    notion.markdown["big"] = ("Partial", True)
    result = await call(tools, "hq_update", {"page_id": "big", "body": "More."})
    assert result["code"] == "page_too_large"
    assert notion.markdown["big"] == ("Partial", True)


async def test_read_pages_long_content(notion, tools):
    notion.add("lectures", "long", Title="Long")
    notion.markdown["long"] = ("a" * 1500 + "b" * 1500, False)
    first = await call(tools, "hq_read", {"page_id": "long", "max_chars": 2000})
    assert first["database"] == "lectures" and first["next_offset"] == 2000 and first["total_chars"] == 3000
    rest = await call(tools, "hq_read", {"page_id": "long", "offset": 2000, "max_chars": 2000})
    assert rest["text"] == "b" * 1000 and rest["next_offset"] is None


async def test_list_filters_by_course(notion, tools):
    notion.add("lectures", "lec-a", Title="A", Course=["course-243"])
    notion.add("lectures", "lec-b", Title="B", Course=["other"])
    result = await call(tools, "hq_list", {"database": "lectures", "course_code": "MIS243"})
    assert [row["id"] for row in result["rows"]] == ["lec-a"]
    bad = await call(tools, "hq_list", {"database": "terms", "state": "Raw"})
    assert bad["status"] == "invalid_arguments"


async def test_only_the_owner_reaches_hq(tools):
    assert not tools["hq_overview"].offered(owner(2))
    result = await call(tools, "hq_overview", {}, owner(2))
    assert result["code"] == "not_authorized"


async def test_disconnected_notion_is_reported(notion):
    hq = NotionHQ(Token(None), INDEX, transport=httpx.MockTransport(notion.handler))
    with pytest.raises(NotionHQError, match="not connected"):
        await hq.map()


def test_descriptions_meet_rule_11():
    hq = NotionHQ(Token(), INDEX)
    for skill in hq_skills(hq):
        assert skill.description.count(". ") >= 3, skill.name
        assert skill.restricted_to == frozenset({"ultron"})
    assert {s.name for s in hq_skills(hq) if s.read_only} == {"hq_overview", "hq_list", "hq_read"}


def test_ultron_holds_the_hq_tools_and_knows_them():
    from app.profiles.registry import ProfileRegistry

    ultron = ProfileRegistry().require("ultron")
    assert {"hq_overview", "hq_list", "hq_read", "hq_create", "hq_update", "hq_file"} <= ultron.tools
    assert "hq_overview" in ultron.character and "hq_file" in ultron.character
    assert "never has to ask" in ultron.character
    assert "read_chat_attachment" in ultron.character and "only a preview" in ultron.character
    assert "hq_create" not in ProfileRegistry().require("speda").tools


async def test_file_writes_a_whole_session_in_one_call(notion, tools):
    notion.add("open_loops", "loop-1", Title="Find the post-midterm chapters", Status="Open")
    result = await call(tools, "hq_file", {"entries": [
        {"database": "materials", "title": "Post-midterm chapters", "course_code": "MIS243", "kind": "Slides",
         "summary": "Ch 4, 5, 6, 10."},
        {"database": "left_for_you", "title": "Ch 4 warm-up", "course_code": "MIS243", "kind": "Quiz",
         "body": "1. Which flows into owner's equity?"},
        {"database": "observations", "title": "Catches up late after midterms", "area": "Habit",
         "evidence": "A month without notes after the midterm.", "date": "2026-12-20"},
        {"database": "open_loops", "title": "Work through Ch 5, 6, 10", "course_code": "MIS243",
         "next_step": "Ch 5 after Ch 4 is done.", "due": "2026-12-27"},
        {"page_id": "loop-1", "status": "Done", "body": "Owner shared them on 2026-12-20."},
        {"database": "journal", "title": "Accounting catch-up planned", "kind": "Session",
         "summary": "Chapters identified, sessions booked, office filed."},
    ]})
    assert result["status"] == "ok" and result["created"] == 5 and result["updated"] == 1
    assert [r["status"] for r in result["results"]] == ["created"] * 4 + ["updated", "created"]
    assert notion.pages["loop-1"]["properties"]["Status"]["select"] == {"name": "Done"}
    created = {notion.key_of(p["parent"]["data_source_id"]) for p in notion.pages.values()
               if p["id"].startswith("new-")}
    assert created == {"materials", "left_for_you", "observations", "open_loops", "journal"}
    observation = next(p for p in notion.pages.values() if p["id"].startswith("new-")
                       and p["parent"]["data_source_id"] == DS["observations"])
    assert observation["properties"]["Status"]["select"] == {"name": "Active"}
    assert observation["properties"]["Last Confirmed"]["date"] == {"start": "2026-12-20"}


async def test_file_reports_each_entry_on_its_own(notion, tools):
    result = await call(tools, "hq_file", {"entries": [
        {"database": "materials", "title": "Slides", "date": "2026-12-20"},
        {"database": "journal", "page_id": "x", "title": "Both"},
        {"database": "journal", "summary": "No title"},
        {"page_id": "outside", "summary": "x"},
        {"database": "journal", "title": "Still filed", "course_code": "NOPE999"},
        {"database": "journal", "title": "Filed anyway"},
    ]})
    assert result["status"] == "partial" and result["created"] == 1 and result["failed"] == 5
    statuses = [r["status"] for r in result["results"]]
    assert statuses == ["invalid_arguments", "invalid_arguments", "invalid_arguments", "refused", "error", "created"]
    assert "date" in result["results"][0]["reason"]
