import json
from types import SimpleNamespace

import httpx
import pytest

from app.services.notion_hq import NotionHQ, NotionHQError, payload
from app.services.slide_reader import saw_pages
from app.skills.notion_hq import hq_skills

INDEX = "11111111-1111-1111-1111-111111111111"
DS = {key: f"ds-{key}" for key in ("terms", "courses", "instructors", "lectures", "materials", "left_for_you",
                                   "journal", "observations", "open_loops", "inbox", "transcript")}
SCHEMAS = {
    "courses": {"Name": "title", "Code": "rich_text", "Status": "select", "Summary": "rich_text",
                "Instructor": "relation", "Term": "relation", "Lectures": "relation", "Materials": "relation",
                "Exam Date": "date"},
    "lectures": {"Title": "title", "Course": "relation", "Date": "date", "Week": "number", "Topics": "multi_select",
                 "State": "select", "Author": "select", "Summary": "rich_text"},
    "materials": {"Title": "title", "Course": "relation", "Kind": "select", "Link": "url", "Author": "select",
                  "Summary": "rich_text", "Files": "files"},
    "journal": {"Title": "title", "Date": "date", "Kind": "select", "Course": "relation", "Summary": "rich_text"},
    "instructors": {"Name": "title", "Teaching Style": "rich_text", "Exam Style": "rich_text"},
    "terms": {"Name": "title", "Status": "select", "Start": "date", "Season": "select", "Academic Year": "rich_text",
              "GPA": "number", "CGPA": "number", "Graded ECTS": "number"},
    "transcript": {"Name": "title", "Code": "rich_text", "Term": "relation", "Course": "relation", "Status": "select",
                   "Midterm": "number", "Final": "number", "Homework": "number", "Attendance": "number",
                   "Overall": "number", "Letter": "select", "ECTS": "number", "Credits": "number", "Note": "rich_text",
                   "Midterm Weight": "number", "Final Weight": "number", "Homework Weight": "number",
                   "Attendance Weight": "number", "Midterm Class Average": "number", "Final Class Average": "number"},
    "left_for_you": {"Title": "title", "Course": "relation", "Kind": "select", "Due": "date", "Status": "select",
                     "Summary": "rich_text"},
    "open_loops": {"Title": "title", "Course": "relation", "Due": "date", "Status": "select", "Next Step": "rich_text"},
    "inbox": {"Title": "title", "Link": "url", "Course": "relation", "Status": "select", "Note": "rich_text"},
    "observations": {"Title": "title", "Area": "select", "Evidence": "rich_text", "Status": "select",
                     "Last Confirmed": "date", "Course": "relation"},
}
INDEX_MD = "The map.\n## Map\n```json\n" + json.dumps({"version": 1, "databases": {
    key: {"database_id": f"db-{key}", "data_source_id": source} for key, source in DS.items()}}) + "\n```\n" + (
    "## Filing protocol\n\nFile every turn unasked.\n\n1. **Courses**: rewrite the summary.\n\n## New term\n\n1. Add it.\n") + (
    '\n- <b>Study Note Playbook</b>: read it: <mention url="https://app.notion.com/p/22222222222222222222222222222222">'
    "Study Note Playbook</mention>\n")
PLAYBOOK = "2" * 32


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
        self.pages, self.markdown, self.calls = {}, {
            INDEX: (INDEX_MD, False), PLAYBOOK: ("Teach visually.", False)}, []
        self.deleted = []
        self.uploads, self.upload_limit, self.fail = {}, 5 * 1024 * 1024, None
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

    def block_call(self, method, block, body):
        """Paragraphs of a page as blocks; a <toggle> holds the paragraphs up to its closing tag."""
        page = block.removeprefix("toggle:").split("~")[0]
        text, _ = self.markdown[page]
        if method == "DELETE":
            lines = text.split("\n\n")
            self.deleted.append(lines.pop(int(block.split("~")[1])))
            self.markdown[page] = ("\n\n".join(lines), False)
            return httpx.Response(200, json={})
        if method == "PATCH":
            marker = int(body["position"]["after_block"]["id"].split("~")[1])
            lines = text.split("\n\n")
            child = body["children"][0]
            kind = child["type"]
            lines.insert(marker + 1, f"[{kind} {child[kind]['file_upload']['id']}: {child[kind]['caption'][0]['text']['content']}]")
            self.markdown[page] = ("\n\n".join(lines), False)
            return httpx.Response(200, json={})
        top, nested, inside = [], [], False
        for index, line in enumerate(text.split("\n\n")):
            clean = line.removesuffix("\n</toggle>")
            item = {"id": f"{page}~{index}", "type": "paragraph", "has_children": False,
                    "paragraph": {"rich_text": [{"plain_text": clean}]}}
            if line.startswith("<toggle>"):
                inside = True
                top.append({"id": f"toggle:{page}", "type": "toggle", "has_children": True, "toggle": {"rich_text": []}})
            else:
                (nested if inside else top).append(item)
            inside = inside and not line.endswith("</toggle>")
        return httpx.Response(200, json={"results": nested if block.startswith("toggle:") else top, "next_cursor": None})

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
        path = request.url.path.removeprefix("/v1")
        if path.endswith("/send"):
            self.calls.append((request.method, path, None))
            self.uploads[path.split("/")[2]] = request.content
            return httpx.Response(200, json={"status": "uploaded"})
        body = json.loads(request.content) if request.content else None
        if path.startswith("/blocks/"):
            self.calls.append((request.method, path, body))
            return self.block_call(request.method, path.split("/")[2], body)
        if self.fail and (failure := self.fail(request.method, path, body)):
            self.calls.append((request.method, path, body))
            if isinstance(failure, Exception):
                raise failure
            return failure
        if path == "/users/me":
            return httpx.Response(200, json={"bot": {"workspace_limits": {
                "max_file_upload_size_in_bytes": self.upload_limit}}})
        if path == "/file_uploads":
            return httpx.Response(200, json={"id": f"up-{len(self.uploads)}"})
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
            assert ("markdown" in body) == ("markdown_version" in body)
            assert body.get("markdown_version", "v2") == "v2"
            self.markdown[page_id] = (body.get("markdown", ""), False)
            return httpx.Response(200, json=self.pages[page_id])
        if parts[0] == "pages" and len(parts) == 3:
            if parts[1] not in self.markdown:
                return httpx.Response(404, json={"code": "object_not_found", "message": "Not shared."})
            assert (body or request.url.params)["markdown_version"] == "v2"
            if request.method == "GET":
                md, truncated = self.markdown[parts[1]]
                return httpx.Response(200, json={"markdown": md, "truncated": truncated})
            if body["type"] == "insert_content":
                assert body["insert_content"]["position"] == {"type": "end"}
                before, truncated = self.markdown[parts[1]]
                self.markdown[parts[1]] = (f"{before}\n\n{body['insert_content']['content']}".strip(), truncated)
                return httpx.Response(200, json={"warnings": [{"code": "unsupported_tag", "message": "Unknown tag foo."}]
                                                 if "<foo>" in body["insert_content"]["content"] else []})
            if body["type"] == "update_content":
                text, truncated = self.markdown[parts[1]]
                warnings, hits = [], 0
                for item in body["update_content"]["content_updates"]:
                    found = text.count(item["old_str"])
                    if found > 1:
                        return httpx.Response(400, json={"code": "validation_error", "message": "Matches several places."})
                    hits += found
                    warnings += [] if found else [{"code": "no_match", "message": f"No match: {item['old_str']}"}]
                    text = text.replace(item["old_str"], item["new_str"])
                if not hits:
                    return httpx.Response(400, json={"code": "validation_error", "message": "Nothing matched."})
                self.markdown[parts[1]] = (text, truncated)
                return httpx.Response(200, json={"warnings": warnings})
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
    return SimpleNamespace(user_id=user_id, timezone="Europe/Istanbul", agent_id="ultron", request_id="r", extra={})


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


async def test_a_field_the_database_lacks_is_reported_and_the_row_is_still_saved(notion, tools):
    result = await call(tools, "hq_create", {"database": "lectures", "title": "x", "area": "Weakness"})
    assert result["status"] == "created" and result["page"]["id"] in notion.pages
    assert result["not_saved"] == ["area"] and "topics" in result["hint"]
    nothing = await call(tools, "hq_update", {"page_id": result["page"]["id"], "area": "Weakness"})
    assert nothing["status"] == "invalid_arguments" and nothing["not_saved"] == ["area"]


DECK = "d" * 32
NOTE = {"database": "left_for_you", "title": "Ch 6", "kind": "Study Note", "body": "z = 5.41"}


async def test_a_study_note_waits_until_its_source_was_read_whole(notion, tools):
    context, before = owner(), set(notion.pages)
    assert (await call(tools, "hq_create", NOTE, context))["status"] == "needs_sources"
    saw_pages(context, DECK, "ch6.pptx", 29, [1, 2, 3, 7])
    refused = await call(tools, "hq_file", {"entries": [{**NOTE, "sources": [{"id": DECK}]}]}, context)
    assert refused["results"][0]["status"] == "source_not_read" and "4-6, 8-29" in refused["results"][0]["unread"][0]
    assert set(notion.pages) == before
    part = await call(tools, "hq_create", {**NOTE, "sources": [{"id": DECK, "first_page": 1, "last_page": 3}]}, context)
    assert part["status"] == "created"
    assert (await call(tools, "hq_create", {**NOTE, "sources": []}))["status"] == "created"


async def test_a_saved_note_is_checked_against_its_source_when_the_turn_ends(notion, monkeypatch):
    from app.services import note_review
    asked = []

    async def judge(client, **args):
        asked.append(args["payload"])
        return {"missing": [{"page": 2, "what": "Type II error"}], "wrong": [], "unsupported": "none"}

    class Reader:
        async def whole(self, context, identity, first, last):
            return ["[Page 1]\nz test", "[Page 2]\nType II error"]

    monkeypatch.setattr(note_review, "ask_json", judge)
    hq = NotionHQ(Token(), INDEX, transport=httpx.MockTransport(notion.handler))
    registry = SimpleNamespace(_skills={"read_chat_attachment": Reader()})
    tools, context = {s.name: s for s in hq_skills(hq, registry)}, owner()
    saw_pages(context, DECK, "ch6.pptx", 2, [1, 2])
    page = (await call(tools, "hq_create", {**NOTE, "sources": [{"id": DECK}]}, context))["page"]["id"]
    for _ in range(2):
        (check,) = context.extra.pop("turn_end_checks").values()
        message = await check()
        assert "Type II error" in message and page in message
        await call(tools, "hq_update", {"page_id": page, "body": "Type II: do not reject a false H0"}, context)
    assert "z = 5.41" in asked[0]["note"] and "Type II: do not reject" in asked[1]["note"]
    assert "turn_end_checks" not in context.extra  # two rounds, then the reply goes out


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


async def test_append_never_reads_or_replaces_the_page(notion, tools):
    rich = '<tabs>\n<tab>\nBonds\n</tab>\n</tabs>\n\n![Chart](https://s3.example/c.svg?X-Amz-Signature=abc)'
    notion.add("lectures", "rich", Title="Rich")
    notion.markdown["rich"] = (rich, True)
    result = await call(tools, "hq_update", {"page_id": "rich", "body": "More."})
    assert result["status"] == "updated" and "warnings" not in result
    assert notion.markdown["rich"][0] == rich + "\n\nMore."
    edits = [(method, body["type"]) for method, path, body in notion.calls if path == "/pages/rich/markdown"]
    assert edits == [("PATCH", "insert_content")]


async def test_syntax_warnings_reach_the_agent(notion, tools):
    notion.add("lectures", "lec-1", Title="Week 1")
    result = await call(tools, "hq_update", {"page_id": "lec-1", "body": "<foo>x</foo>"})
    assert result["warnings"] == ["Unknown tag foo."]


async def test_expiring_file_links_are_never_written_back(notion, tools):
    notion.add("lectures", "lec-1", Title="Week 1", State="Raw")
    notion.markdown["lec-1"] = ("Original", False)
    body = "![Chart](https://prod-files-secure.s3.amazonaws.com/c.png?X-Amz-Date=1&X-Amz-Signature=abc)"
    result = await call(tools, "hq_update", {"page_id": "lec-1", "state": "Studied", "body": body, "body_mode": "replace"})
    assert result["code"] == "expiring_link"
    assert notion.markdown["lec-1"][0] == "Original"
    assert notion.pages["lec-1"]["properties"]["State"]["select"] == {"name": "Raw"}


async def test_a_rejected_body_leaves_no_row(notion, tools):
    before = set(notion.pages)
    notion.fail = lambda method, path, body: httpx.Response(400, json={
        "code": "validation_error", "message": "Markdown errors blocked parsing"}) if path == "/pages" else None
    result = await call(tools, "hq_create", {"database": "materials", "title": "x", "body": "text ![a](b) text"})
    assert result["code"] == "validation_error" and "blocked parsing" in result["message"]
    assert set(notion.pages) == before
    assert [path for method, path, _ in notion.calls if method == "PATCH"] == []


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("slow"), httpx.Response(504, json={})])
async def test_an_unconfirmed_write_is_reported_and_not_repeated(notion, tools, failure):
    notion.add("lectures", "lec-1", Title="Week 1")
    notion.fail = lambda method, path, body: failure if method == "PATCH" and path.endswith("/markdown") else None
    result = await call(tools, "hq_update", {"page_id": "lec-1", "body": "Once."})
    assert result["code"] == "unknown_outcome"
    assert sum(path == "/pages/lec-1/markdown" for _, path, _ in notion.calls) == 1


async def test_overview_lists_what_needs_upkeep(notion, tools):
    notion.add("courses", "course-411", Name="Supply Chain", Code="MAR411", Status="Active",
               **{"Exam Date": "2999-01-08T14:00:00+03:00"})
    notion.add("left_for_you", "n3", Title="Ch 1", Kind="Study Note", Status="Read", Course=["course-411"])
    notion.add("left_for_you", "n4", Title="Ch 2", Kind="Study Note", Status="Read", Due="2999-01-08", Course=["course-411"])
    notion.add("left_for_you", "n5", Title="Ch 0", Kind="Study Note", Status="Done", Course=["course-411"])
    notion.add("left_for_you", "n1", Title="Ch 4", Kind="Study Note", Status="Unread", Due="2020-01-01", Course=["course-243"])
    notion.add("left_for_you", "n2", Title="Later", Kind="Quiz", Status="Unread", Due="2999-01-01")
    notion.add("open_loops", "l1", Title="No date", Status="Open")
    assert (await call(tools, "hq_overview", {}))["upkeep"] == {
        "overdue_left_for_you": [{"id": "n1", "title": "Ch 4", "due": "2020-01-01"}], "overdue_open_loops": [],
        "active_courses_without_a_study_note": [],
        "left_for_you_without_a_course": [{"id": "n2", "title": "Later"}],
        "study_notes_not_due_on_exam_day": [{"id": "n3", "title": "Ch 1", "due": None}],
        "active_courses_without_an_exam_date": ["MIS243"],
        "transcript_missing_scores": [], "active_courses_not_in_transcript": ["MIS243", "MAR411"],
        "terms_with_an_outdated_gpa": []}


def graded(notion, page_id, code, term, letter, ects, status="Passed", **more):
    notion.add("transcript", page_id, Name=code, Code=code, Term=[term], Status=status, ECTS=ects,
               **({"Letter": letter} if letter else {}), **more)


async def test_a_new_grade_moves_the_gpa_of_its_term_and_every_later_one(notion, tools):
    notion.add("terms", "term-0", Name="2025-26 Fall", Status="Past", Season="Fall", **{"Academic Year": "2025-26"})
    notion.pages["term-1"]["properties"].update({"Season": notion_value("select", "Fall"),
                                                 "Academic Year": notion_value("rich_text", "2026-27")})
    graded(notion, "t1", "MIS141", "term-0", "CC", 4, Final=50)
    graded(notion, "t2", "MIS215", "term-1", None, 5, status="In Progress")
    done = await call(tools, "hq_file", {"entries": [
        {"database": "transcript", "title": "Programming I", "code": "mis 111", "term_id": "term-0", "status": "Passed",
         "letter": "BA", "ects": 6, "overall": 87, "final": 91},
        {"database": "transcript", "title": "Turkish", "code": "TUR101", "term_id": "term-1", "status": "Exempt",
         "letter": "AA", "ects": 2}]})
    assert done["created"] == 2 and "gpa_not_updated" not in done
    values = lambda t: {k: v.get("number") for k, v in notion.pages[t]["properties"].items() if v["type"] == "number"}
    assert values("term-0") == {"GPA": 2.9, "CGPA": 2.9, "Graded ECTS": 10}
    assert values("term-1") == {"GPA": None, "CGPA": 3.08, "Graded ECTS": 2}  # no term GPA while a course is open
    result = await call(tools, "hq_overview", {})
    assert result["transcript"]["cgpa"] == 3.08 and len(result["transcript"]["courses"]) == 4
    assert result["upkeep"]["terms_with_an_outdated_gpa"] == []


async def test_a_saved_grade_survives_a_failed_gpa_update(notion, tools):
    graded(notion, "t1", "MIS141", "term-1", None, 4)
    notion.fail = lambda method, path, body: httpx.Response(400, json={"code": "validation_error", "message": "No."}) \
        if method == "PATCH" and path == "/pages/term-1" else None
    result = await call(tools, "hq_update", {"page_id": "t1", "letter": "CC"})
    assert result["status"] == "updated" and "grade is saved" in result["gpa_not_updated"]


async def test_overview_names_the_scores_the_transcript_lacks(notion, tools):
    notion.add("courses", "past", Name="Past exam", Code="AAA101", Status="Active", **{"Exam Date": "2020-01-08"})
    notion.add("courses", "ahead", Name="Exam ahead", Code="BBB101", Status="Active", **{"Exam Date": "2999-01-08"})
    graded(notion, "a", "AAA101", "term-1", None, 4, status="In Progress", Course=["past"], Midterm=70)
    graded(notion, "b", "BBB101", "term-1", None, 4, status="In Progress", Course=["ahead"])
    graded(notion, "c", "MIS243", "term-1", None, 4, status="In Progress", Course=["course-243"])
    upkeep = (await call(tools, "hq_overview", {}))["upkeep"]
    assert upkeep["transcript_missing_scores"] == [{"id": "a", "code": "AAA101", "missing": ["Final", "Letter"]},
                                                   {"id": "b", "code": "BBB101", "missing": ["Midterm"]}]
    assert upkeep["active_courses_not_in_transcript"] == []


class Calendar:
    """The registry as hq_overview sees it: one authorized, possibly failing, calendar tool."""
    _mcp_original_names = {"google_calendar__calendar_list_events": "calendar_list_events"}

    def __init__(self, result="- [e1] 2027-01-11T11:00:00+03:00 — MIS 243 Final", offered=True):
        self.result, self.is_offered, self.calls = result, offered, []

    def list_tools(self, context, include_deferred=False):
        return [{"name": name} for name in self._mcp_original_names] if self.is_offered else []

    async def execute(self, name, args, context):
        self.calls.append((name, args))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_overview_carries_the_calendar_or_says_it_is_missing(notion):
    async def overview(calendar):
        hq = NotionHQ(Token(), INDEX, transport=httpx.MockTransport(notion.handler))
        return await call({s.name: s for s in hq_skills(hq, calendar)}, "hq_overview", {})

    calendar = Calendar()
    assert "11:00" in (await overview(calendar))["calendar"]
    name, args = calendar.calls[0]
    assert name == "google_calendar__calendar_list_events" and args["time_min"] < args["time_max"]
    for broken in (Calendar(result=RuntimeError("down")), Calendar(offered=False), None):
        result = await overview(broken)
        assert result["status"] == "ok" and "do not change any date" in result["calendar"]


async def test_exam_date_is_filed_on_the_course(notion, tools):
    when = "2027-01-11T11:00:00+03:00"
    assert (await call(tools, "hq_update", {"page_id": "course-243", "exam_date": when}))["status"] == "updated"
    assert (await call(tools, "hq_overview", {}))["courses"][0]["exam_date"] == when


async def test_overview_carries_the_playbook_and_survives_without_it(notion, tools):
    assert (await call(tools, "hq_overview", {}))["study_note_playbook"] == "Teach visually."
    await call(tools, "hq_overview", {})
    assert sum(path == f"/pages/{PLAYBOOK}/markdown" for _, path, _ in notion.calls) == 1

    del notion.markdown[PLAYBOOK]
    fresh = {s.name: s for s in hq_skills(NotionHQ(Token(), INDEX, transport=httpx.MockTransport(notion.handler)))}
    result = await call(fresh, "hq_overview", {})
    assert result["status"] == "ok" and result["study_note_playbook"].startswith("Unavailable")


def sharing(monkeypatch, **documents):
    async def shared_original(self, context, attachment_id):
        return documents.get(attachment_id)

    monkeypatch.setattr("app.skills.notion_hq.Attachments.__init__", lambda self, coordination: None)
    monkeypatch.setattr("app.skills.notion_hq.Attachments.shared_original", shared_original)
    return SimpleNamespace(**vars(owner()), coordination=object(), room_id="room")


async def test_a_shared_deck_is_stored_and_existing_files_stay(notion, tools, monkeypatch):
    deck, notes = "a" * 32, "b" * 32
    context = sharing(monkeypatch, **{deck: ("Ch 14.pptx", "application/pptx", b"deck-bytes"),
                                      notes: ("notes.pdf", "application/pdf", b"pdf-bytes")})
    created = await call(tools, "hq_create", {"database": "materials", "title": "Ch 14", "attachments": [deck]}, context)
    page_id = created["page"]["id"]
    assert b"deck-bytes" in notion.uploads["up-0"] and created["page"]["properties"]["Files"] == ["Ch 14.pptx"]

    updated = await call(tools, "hq_update", {"page_id": page_id, "attachments": [deck, notes]}, context)
    assert updated["page"]["properties"]["Files"] == ["Ch 14.pptx", "notes.pdf"]
    assert len(notion.uploads) == 2


async def test_attachments_are_refused_when_too_large_unshared_or_misplaced(notion, tools, monkeypatch):
    deck = "a" * 32
    context, before = sharing(monkeypatch, **{deck: ("big.pptx", "application/pptx", b"x" * 100)}), set(notion.pages)
    notion.upload_limit = 50
    args = {"database": "materials", "title": "Big", "attachments": [deck]}
    assert (await call(tools, "hq_create", args, context))["code"] == "file_too_large"
    assert (await call(tools, "hq_create", {**args, "attachments": ["c" * 32]}, context))["code"] == "attachment_unavailable"
    assert (await call(tools, "hq_create", args))["code"] == "attachment_unavailable"
    assert set(notion.pages) == before
    assert "attachments" in (await call(tools, "hq_create", {**args, "database": "journal"}, context))["not_saved"]
    assert not notion.uploads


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
        {"database": "courses", "page_id": "course-243", "summary": "Both given"},
        {"database": "journal", "summary": "No title"},
        {"page_id": "outside", "summary": "x"},
        {"database": "journal", "title": "Still filed", "course_code": "NOPE999"},
        {"database": "journal", "title": "Filed anyway"},
    ]})
    assert result["status"] == "partial" and result["created"] == 2 and result["updated"] == 1 and result["failed"] == 3
    assert result["saved_without_some_fields"] == 1
    statuses = [r["status"] for r in result["results"]]
    assert statuses == ["created", "updated", "invalid_arguments", "refused", "error", "created"]
    assert result["results"][0]["not_saved"] == ["date"]


CHART = "```chart\n" + json.dumps({"type": "line", "title": "Balance", "caption": "It falls", "x": ["2025", "2026"],
                                  "series": [{"name": "Loan", "values": [20000, 15000]}]}) + "\n```"
EXPLORE = "```explore\n" + json.dumps({
    "title": "PV", "caption": "Drag it", "inputs": [{"id": "rate", "label": "Rate", "min": 1, "max": 9, "step": 1, "value": 5}],
    "outputs": [{"id": "pv", "label": "Present value", "formula": "1000/(1+rate/100)**5"}],
    "plot": {"input": "rate", "output": "pv"}}) + "\n```"


async def test_visuals_are_drawn_and_placed_where_they_were_written(notion, tools):
    body = f"Intro\n\n{CHART}\n\n<toggle>\nTry\n\n{EXPLORE}\n\nEnd\n</toggle>"
    created = await call(tools, "hq_create", {"database": "materials", "title": "Visual", "body": body})
    assert created["status"] == "created" and "warnings" not in created
    text = notion.markdown[created["page"]["id"]][0]
    assert text.split("\n\n") == ["Intro", "[image up-0: It falls]", "<toggle>\nTry", "[embed up-1: Drag it]", "End\n</toggle>"]
    assert all(marker.startswith("VISUAL-") for marker in notion.deleted) and len(notion.deleted) == 2
    assert b"<svg" in notion.uploads["up-0"] and b"Math.pow" in notion.uploads["up-1"]


async def test_a_bad_visual_stops_the_whole_write(notion, tools):
    before = set(notion.pages)
    broken = CHART.replace("[20000, 15000]", "[20000]")
    result = await call(tools, "hq_create", {"database": "materials", "title": "x", "body": f"{EXPLORE}\n\n{broken}"})
    assert result["code"] == "invalid_visual" and "Visual 2 (chart)" in result["message"]
    assert set(notion.pages) == before and not notion.uploads


async def test_a_visual_that_cannot_be_placed_is_reported_not_raised(notion, tools, monkeypatch):
    async def swap(self, *_):
        raise NotionHQError("unknown_outcome", "Not confirmed.")
    monkeypatch.setattr(NotionHQ, "_swap", swap)
    result = await call(tools, "hq_create", {"database": "materials", "title": "x", "body": CHART})
    assert result["status"] == "created" and "Not confirmed." in result["warnings"][0]


async def test_kept_images_read_short_and_cannot_be_written_back(notion, tools):
    notion.add("lectures", "pic", Title="Pic")
    notion.markdown["pic"] = ('<image source="https://s3.example/a.png?X-Amz-Date=1&X-Amz-Signature=abc&x=1">\nA\n</image>', False)
    text = (await call(tools, "hq_read", {"page_id": "pic"}))["text"]
    assert text == '<image source="notion-file:kept-on-page">\nA\n</image>'
    result = await call(tools, "hq_update", {"page_id": "pic", "body": text, "body_mode": "replace"})
    assert result["code"] == "expiring_link"


async def test_a_course_keeps_one_row_however_it_is_filed(notion, tools):
    before = len(notion.pages)
    filed = await call(tools, "hq_file", {"entries": [
        {"database": "courses", "title": "MIS243 — General Accounting", "course_code": "mis 243", "summary": "Ch 14 done."}]})
    assert filed["results"][0]["status"] == "updated" and len(notion.pages) == before
    row = notion.pages["course-243"]["properties"]
    assert row["Summary"]["rich_text"][0]["text"]["content"] == "Ch 14 done."
    assert "MIS243 —" not in json.dumps(row["Name"], ensure_ascii=False)
    nameless = await call(tools, "hq_create", {"database": "courses", "title": "Something"})
    assert nameless["status"] == "invalid_arguments" and len(notion.pages) == before
    new = await call(tools, "hq_create", {"database": "courses", "title": "New Course", "code": "ABC 101"})
    assert new["status"] == "created" and "not_saved" not in new


async def test_the_same_note_is_not_filed_twice(notion, tools):
    args = {"database": "materials", "title": "Ch 8 slides", "course_code": "MIS243", "kind": "Slides"}
    first = await call(tools, "hq_create", args)
    again = await call(tools, "hq_create", args)
    assert first["status"] == "created"
    assert again["status"] == "exists" and again["page"]["id"] == first["page"]["id"]


async def test_one_passage_is_corrected_without_rewriting_the_page(notion, tools):
    made = await call(tools, "hq_create", {"database": "materials", "title": "Ch 8", "course_code": "MIS243",
                                           "kind": "Slides", "body": "df = 2.\n\nThe rest stays."})
    page = made["page"]["id"]
    fixed = await call(tools, "hq_update", {"page_id": page, "body": "Added.", "corrections": [
        {"old_text": "df = 2.", "new_text": "df = 6."}, {"old_text": "not there", "new_text": "x"}]})
    assert fixed["status"] == "updated" and fixed["warnings"] == ["No match: not there"]
    assert notion.markdown[page][0] == "df = 6.\n\nThe rest stays.\n\nAdded."
    missed = await call(tools, "hq_update", {"page_id": page, "corrections": [{"old_text": "gone", "new_text": "x"}]})
    assert missed["status"] == "error"
