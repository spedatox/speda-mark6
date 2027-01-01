"""Ultron's Notion headquarters, as five verbs over the HQ Index map."""
import asyncio
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.services.notion_hq import DATABASES, NotionHQError, normalize_code, stale_terms
from app.services.note_review import MAX_ROUNDS, SOURCE_CHARS, review, review_message
from app.services.room_attachments import Attachments
from app.services.slide_reader import MAX_READ_PAGES, unread
from app.services.transcript import final_needed
from app.skills.base import Skill

logger = logging.getLogger(__name__)

# Notion is an app-scoped credential connected by the owner (see NotionMCPClient.allowed_users).
OWNER_USERS = frozenset({1})
CALENDAR_SECONDS = 8
WRITABLE = ("lectures", "materials", "left_for_you", "journal", "observations", "open_loops",
            "inbox", "instructors", "courses", "terms", "transcript")

# Tool argument -> Notion property name. An argument applies only to databases whose schema has
# the property; anything else is refused so the model learns which fields belong where.
FIELDS = {
    "title": "title", "summary": "Summary", "kind": "Kind", "state": "State", "status": "Status",
    "week": "Week", "topics": "Topics", "area": "Area", "evidence": "Evidence", "next_step": "Next Step",
    "link": "Link", "note": "Note", "due": "Due", "code": "Code", "email": "Email", "office": "Office",
    "teaching_style": "Teaching Style", "exam_style": "Exam Style", "academic_year": "Academic Year",
    "season": "Season", "start": "Start", "end": "End", "exam_date": "Exam Date",
    "midterm": "Midterm", "final": "Final", "homework": "Homework", "attendance": "Attendance", "overall": "Overall",
    "letter": "Letter", "ects": "ECTS", "credits": "Credits", "midterm_weight": "Midterm Weight",
    "final_weight": "Final Weight", "homework_weight": "Homework Weight", "attendance_weight": "Attendance Weight",
    "midterm_class_average": "Midterm Class Average", "final_class_average": "Final Class Average",
}
DATE_PROPERTIES = ("Date", "Last Confirmed")
CREATE_DEFAULTS = {"left_for_you": {"Status": "Unread"}, "open_loops": {"Status": "Open"},
                   "inbox": {"Status": "Unsorted"}, "lectures": {"State": "Cleaned"},
                   "observations": {"Status": "Active"}, "transcript": {"Status": "In Progress"}}

# Notion-flavored Markdown v2 and the visuals note_visuals draws. The full guide rides on hq_create only.
_SYNTAX = (
    "Notion Markdown; blank line between blocks, no indentation inside tags, every tag closed. Colours: gray, brown, "
    "orange, yellow, green, blue, purple, pink, red, each also as blue_bg.\n"
    "Text: <span color=\"red\">word</span>, <b>, inline math $x^2$; amounts without dollar signs. "
    "<table-of-contents color=\"gray\" />. Block equations: a line holding only $$, the formula, a line holding only $$.\n"
    "<callout icon=\"💡\" color=\"yellow_bg\">\nText\n</callout>\n"
    "<toggle heading=\"h3\">\nTitle\n\nHidden content of any kind, such as an answer\n</toggle> (heading is optional; text after </toggle> is not hidden)\n"
    "<tabs>\n<tab icon=\"📉\">\nTab title\n\nContent\n</tab>\n</tabs>\n"
    "<columns>\n<column>\nContent\n</column>\n<column>\nContent\n</column>\n</columns>\n"
    "<table fit-page-width=\"true\" header-row=\"true\">\n<tr color=\"gray_bg\">\n<td>Account</td>\n<td>Debit</td>\n</tr>\n"
    "<tr>\n<td>Cash</td>\n<td color=\"blue_bg\">500</td>\n</tr>\n</table>\n"
    "Diagrams: ```mermaid fences (graph TD, sequenceDiagram, timeline, mindmap), node labels in quotes; no brackets or parentheses in mindmap text.\n"
    "Charts: a ```chart fence holding JSON is drawn and placed right there, also inside toggles, tabs and columns: "
    '{"type":"line|bar|stacked|flow","title":"...","caption":"the takeaway","y_label":"optional","x":["2025","2026"],'
    '"series":[{"name":"Interest","values":[1200,900]}],"reference":{"label":"Face value","value":1000}}. '
    "Up to 4 series; flow is one series of money in (+) and out (-).\n"
    "Interactive tools: an ```explore fence holding JSON becomes sliders with live results and a graph: "
    '{"title":"...","caption":"what to try","inputs":[{"id":"rate","label":"Market rate","unit":"%","min":1,"max":15,'
    '"step":0.5,"value":8}],"outputs":[{"id":"pv","label":"Present value","formula":"1000/(1+rate/100)**5"}],'
    '"plot":{"input":"rate","output":"pv"}}. Formulas use input ids and earlier output ids, + - * / **, '
    "min, max, abs, sqrt, log, exp, round, and 'a if x > y else b'.\n"
    "Never write other HTML, scripts or image links of your own."
)
_SYNTAX_SHORT = "Same Notion Markdown, ```chart and ```explore blocks as the body field of hq_create. "

# Which fields each database takes, for the model that fills them in. The live schema still decides.
_TAKES = (
    "All take title and body. lectures: course_code, date, week, topics, state, summary. materials: course_code, kind, "
    "link, attachments, summary. left_for_you: course_code, kind, status, due, summary, sources. journal: date, kind, "
    "summary, course_code. observations: area, evidence, date, status, course_code; no summary, the title is the claim. "
    "open_loops: next_step, due, status, course_code; no summary, say what is open in title and next_step. inbox: note, "
    "link, status. instructors: email, office, teaching_style, exam_style. courses: code, summary, status, exam_date, "
    "term_id, instructor_ids. Changing an existing row needs its page_id from hq_overview or hq_list; never invent one."
)

_SCORE = {"type": "number", "minimum": 0, "maximum": 100}
_FIELD_SCHEMA = {
    "title": {"type": "string", "maxLength": 300, "description": "Row title. Lectures: 'Week 5 — Depreciation methods'."},
    "course_code": {"type": "string", "maxLength": 16, "description": "Course code as in the timetable, e.g. MIS243. Links the row to that course."},
    "date": {"type": "string", "description": "ISO date (YYYY-MM-DD). Lecture date, journal date, or when an observation was last confirmed."},
    "due": {"type": "string", "description": "ISO date the item is due (Left For You, Open Loops)."},
    "summary": {"type": "string", "maxLength": 1500, "description": "One line (under 300 characters) describing the content, scannable without opening the page."},
    "body": {"type": "string", "maxLength": 100000, "description": "Page content: the notes, study note, journal entry or pack itself. In English, or in Turkish when the owner asked for Turkish. " + _SYNTAX},
    "attachments": {"type": "array", "items": {"type": "string", "pattern": r"^(?:[a-f0-9]{32}|project:[1-9][0-9]{0,9})$"},
                    "maxItems": 5, "description": "Materials: ids of documents the owner shared in this conversation (as read_chat_attachment takes them) to store on the row as files. Files already on the row stay."},
    "sources": {"type": "array", "maxItems": 5, "description": "Required for a Study Note: the shared documents it is written from, each read completely in this turn (slides=true). Use an empty list only when it is not written from a shared document. Give first_page and last_page when it covers only part of one. The saved note is checked against them.",
                "items": {"type": "object", "additionalProperties": False, "required": ["id"], "properties": {
                    "id": {"type": "string", "pattern": r"^(?:[a-f0-9]{32}|project:[1-9][0-9]{0,9})$"},
                    "first_page": {"type": "integer", "minimum": 1}, "last_page": {"type": "integer", "minimum": 1}}}},
    "kind": {"type": "string", "description": "Materials: Compiled Notes, Cheat Sheet, Study Notes, Practice Test, Past Exam, Slides, Reading, Syllabus, Link. Left For You: Study Note, Revision Pack, Quiz, Heads-up. Journal: Session, Job, Decision, Maintenance."},
    "state": {"type": "string", "enum": ["Raw", "Cleaned", "Studied"], "description": "Lectures only."},
    "status": {"type": "string", "description": "Left For You: Unread, Read, Done. Open Loops: Open, Done, Dropped. Inbox: Unsorted, Filed. Observations: Active, Resolved. Courses: Active, Upcoming, Archived. Terms: Current, Upcoming, Past. Transcript: In Progress, Passed, Failed, Exempt."},
    "week": {"type": "integer", "minimum": 1, "maximum": 30, "description": "Lectures: week of term."},
    "topics": {"type": "array", "items": {"type": "string", "maxLength": 80}, "maxItems": 12, "description": "Lectures: short topic tags."},
    "area": {"type": "string", "enum": ["Weakness", "Strength", "Habit", "Instructor", "Exam Pattern"], "description": "Observations only."},
    "evidence": {"type": "string", "maxLength": 1000, "description": "Observations: what the claim rests on."},
    "next_step": {"type": "string", "maxLength": 500, "description": "Open Loops: the next concrete action."},
    "link": {"type": "string", "maxLength": 2000, "description": "URL (Materials, Inbox)."},
    "note": {"type": "string", "maxLength": 1000, "description": "Inbox: what the item is and where it should go. Transcript: anything unusual about the grade."},
    "code": {"type": "string", "maxLength": 16, "description": "Courses and Transcript: the course code itself."},
    "exam_date": {"type": "string", "description": "Courses: the next exam as Google Calendar has it, ISO with time and offset, e.g. 2027-01-11T11:00:00+03:00."},
    "term_id": {"type": "string", "description": "Courses and Transcript: page ID of the Terms row."},
    "instructor_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 4, "description": "Courses: page IDs of Instructors rows."},
    "email": {"type": "string", "maxLength": 200}, "office": {"type": "string", "maxLength": 200},
    "teaching_style": {"type": "string", "maxLength": 2000, "description": "Instructors: how they teach and what they stress."},
    "exam_style": {"type": "string", "maxLength": 2000, "description": "Instructors: what their exams test and how."},
    "academic_year": {"type": "string", "maxLength": 16}, "season": {"type": "string", "enum": ["Fall", "Spring", "Summer"]},
    "start": {"type": "string", "description": "Terms: ISO start date."}, "end": {"type": "string", "description": "Terms: ISO end date."},
    "midterm": {**_SCORE, "description": "Transcript: midterm score out of 100."},
    "final": {**_SCORE, "description": "Transcript: final exam score out of 100."},
    "homework": {**_SCORE, "description": "Transcript: average of assignments, labs, quizzes and projects."},
    "attendance": {**_SCORE, "description": "Transcript: attendance score, when the course grades it."},
    "midterm_weight": {**_SCORE, "description": "Transcript: percent of the course grade; also final_weight, homework_weight, attendance_weight. Together 100."},
    "final_weight": _SCORE, "homework_weight": _SCORE, "attendance_weight": _SCORE,
    "overall": {**_SCORE, "description": "Transcript: the overall score OBS published (Ort.)."},
    "letter": {"type": "string", "enum": ["AA", "BA", "BB", "CB", "CC", "DC", "DD", "FD", "FF"],
               "description": "Transcript: the letter OBS published. Grading is on a curve, so never work it out from a score."},
    "ects": {"type": "number", "minimum": 0, "maximum": 60}, "credits": {"type": "number", "minimum": 0, "maximum": 60},
    "midterm_class_average": _SCORE, "final_class_average": _SCORE,
}


def _result(**data):
    return json.dumps(data, ensure_ascii=False, default=str)


def _brief(rows):
    """Rows without the title duplicate and relation ID lists, which only cost tokens here."""
    return [{"id": r["id"], "title": r["title"],
             **{k: v for k, v in r["properties"].items()
                if k not in {"Title", "Name"} and (k == "Topics" or not isinstance(v, list))}}
            for r in rows]


def _failure(error):
    return _result(status="error", code=error.code, message=error.message)


class _HQSkill(Skill):
    restricted_to = frozenset({"ultron"})
    requires_network = True

    def __init__(self, hq, registry=None):
        self.hq = hq
        self.registry = registry

    def offered(self, context):
        return getattr(context, "user_id", None) in OWNER_USERS

    async def execute(self, args, context):
        if getattr(context, "user_id", None) not in OWNER_USERS:
            return _result(status="error", code="not_authorized", message="Notion HQ belongs to the owner.")
        try:
            result = await self.run(args, context)
        except NotionHQError as error:
            return _failure(error)
        return result if self.read_only else await self.settle(result)

    async def settle(self, result):
        """After a transcript write, bring every term's GPA along. The grade is already saved, so only report a failure."""
        data = json.loads(result)
        if not any(r.get("database") == "transcript" and r.get("status") in ("created", "updated")
                   for r in data.get("results") or [data]):
            return result
        try:
            await self.hq.refresh_gpa()
        except NotionHQError as error:
            data["gpa_not_updated"] = f"The grade is saved, but the terms' GPA figures are not: {error.message}"
        return _result(**data)

    async def run(self, args, context):
        raise NotImplementedError

    async def values(self, key, args, context, creating):
        """Map tool arguments onto the database's own properties; also return the arguments it has no property for."""
        schema = await self.hq.schema(key)
        date_prop = next((p for p in DATE_PROPERTIES if p in schema), None)
        mapping = {**FIELDS, "date": date_prop, "term_id": "Term", "instructor_ids": "Instructor",
                   "course_code": "Course"}
        values, refused = {}, []
        if args.get("attachments") and "Files" not in schema:
            refused.append("attachments")
        for argument, prop in mapping.items():
            if argument not in args:
                continue
            if prop != "title" and prop not in schema:
                refused.append(argument)
            elif argument == "course_code":
                values[prop] = [(await self.hq.course(args[argument]))["id"]]
            elif argument == "code":
                values[prop] = normalize_code(args[argument])
            else:
                values[prop] = args[argument]
        if creating:
            if "Author" in schema:
                values.setdefault("Author", "Ultron")
            for prop, default in CREATE_DEFAULTS.get(key, {}).items():
                values.setdefault(prop, default)
            if key == "journal" and "Date" not in values:
                values["Date"] = datetime.now(ZoneInfo(context.timezone or "UTC")).date().isoformat()
        return values, refused

    async def not_saved(self, key, refused):
        """Say which fields this database lacks, beside a row that was saved with the rest."""
        if not refused:
            return {}
        schema = await self.hq.schema(key)
        names = {**FIELDS, "course_code": "Course", "date": next((p for p in DATE_PROPERTIES if p in schema), None)}
        takes = sorted(a for a, prop in names.items() if prop == "title" or prop in schema)
        return {"not_saved": refused, "hint": f"{key} has no such field. It takes: {', '.join(takes)}, body. If what "
                                              "you wrote there matters, put it in one of those with hq_update."}

    def check_later(self, context, page_id, title, sources):
        """Compare a study note with its sources once the turn's work is done; see note_review."""
        rounds = context.extra.setdefault("note_reviews", {})
        kept = context.extra.setdefault("note_sources", {})
        sources = kept[page_id] = sources or kept.get(page_id)
        if not sources or rounds.get(page_id, 0) >= MAX_ROUNDS:
            return

        async def check():
            rounds[page_id] = rounds.get(page_id, 0) + 1
            reader = self.registry._skills.get("read_chat_attachment") if self.registry else None
            if reader is None:
                return None
            pages = []
            for source in sources:
                pages += await reader.whole(context, source["id"], source.get("first_page", 1), source.get("last_page"))
            text = "\n\n".join(pages)
            try:
                note, partial = await self.hq.markdown(page_id)
            except NotionHQError:
                return review_message(title, page_id, None)
            complete = text and not partial and len(text) <= SOURCE_CHARS
            return review_message(title, page_id, await review(context, note, text) if complete else None)

        context.extra.setdefault("turn_end_checks", {})[f"note:{page_id}"] = check

    async def attach(self, args, context, page=None):
        """Upload shared documents and return the full Files list, keeping what the row already holds."""
        current = ((page or {}).get("properties", {}).get("Files") or {}).get("files") or []
        names, new = {item.get("name") for item in current}, []
        if not (getattr(context, "coordination", None) and getattr(context, "room_id", None)):
            raise NotionHQError("attachment_unavailable", "No shared documents are available in this turn.")
        for attachment_id in args["attachments"]:
            source = await Attachments(context.coordination).shared_original(context, attachment_id)
            if source is None:
                raise NotionHQError("attachment_unavailable", f"Document {attachment_id} was not shared in this conversation.")
            name, mime, data = source
            if name not in names:
                names.add(name)
                new.append(await self.hq.upload(name, mime, data))
        return [*current, *new]


class HQOverviewSkill(_HQSkill):
    name = "hq_overview"
    read_only = True
    description = (
        "Open Ultron HQ in Notion and return its current state in one call: the filing protocol, the study note playbook, the current term, "
        "this term's courses (code, name, instructors, page IDs), unread Left For You items, open loops, active "
        "observations, unsorted inbox items and the most recent lectures. Use it at the start of any academic work in Notion — studying, note-taking, preparing "
        "a pack, or when the owner asks what is in the workspace — so you know the page IDs before reading or writing. "
        "Do not use it to read note contents (use hq_read) or to search a whole database (use hq_list); attendance "
        "is not here. Returns JSON with filing_protocol, study_note_playbook (the owner-approved standard every "
        "Study Note must follow), calendar (the owner's Google Calendar for the next 30 days, which every date in HQ must agree with), upkeep (overdue items, items "
        "with no course, study notes not due on their course's exam day, courses with no exam date or no study note, scores missing from the transcript), transcript (every course's scores, "
        "letter and ECTS, each term's GPA, the CGPA, and what each open final needs, all calculated: quote them, never redo them), term, courses, left_for_you, "
        "open_loops, observations, inbox and recent_lectures, each row carrying its page id, title, summary and key properties."
    )
    input_schema = {"type": "object", "properties": {}, "additionalProperties": False}

    async def calendar(self, context):
        """The next 30 days of the primary calendar through the normal tool authorization, or why it is missing."""
        missing = "Could not be read; do not change any date in HQ until calendar_list_events works."
        if self.registry is None:
            return missing
        names = getattr(self.registry, "_mcp_original_names", {})
        name = next((tool["name"] for tool in self.registry.list_tools(context, include_deferred=True)
                     if names.get(tool["name"], tool["name"]) == "calendar_list_events"), None)
        if name is None:
            return missing
        now = datetime.now(ZoneInfo("UTC")).replace(microsecond=0)
        try:
            async with asyncio.timeout(CALENDAR_SECONDS):
                return str(await self.registry.execute(name, {
                    "time_min": f"{now:%Y-%m-%dT%H:%M:%SZ}", "time_max": f"{now + timedelta(days=30):%Y-%m-%dT%H:%M:%SZ}",
                    "max_results": 50}, context))
        except Exception as error:
            logger.warning("hq_calendar_unavailable", extra={"error_type": type(error).__name__})
            return missing

    @staticmethod
    def transcript(records, active, exam_day, today, upkeep):
        """The transcript as the agent reads it; what it lacks goes onto the upkeep list."""
        rows, terms, totals = records
        names, courses, missing = {term["id"]: term["title"] for term in terms}, [], []
        for row, brief in zip(rows, _brief(rows)):
            props = row["properties"]
            needed = final_needed(props)
            courses.append({**brief, "Term": [names.get(t, t) for t in props.get("Term", [])],
                            **({"final_needed": needed} if needed else {})})
            exam = next((exam_day[c] for c in props.get("Course", []) if c in exam_day), None)
            status, lacks = props.get("Status"), []
            if status == "In Progress" and exam:
                lacks = [part for part, due in (("Midterm", True), ("Final", exam < today), ("Letter", exam < today))
                         if due and props.get(part) is None]
            elif status in ("Passed", "Failed"):
                lacks = [part for part in ("Final", "Letter") if props.get(part) is None]
            if lacks:
                missing.append({"id": row["id"], "code": props.get("Code"), "missing": lacks})
        listed = {code for row in rows if (code := row["properties"].get("Code"))}
        upkeep["transcript_missing_scores"] = missing
        upkeep["active_courses_not_in_transcript"] = [c["code"] or c["name"] for c in active if c["code"] not in listed]
        upkeep["terms_with_an_outdated_gpa"] = [names[term] for term, _ in stale_terms(terms, totals)]
        return {**totals, "courses": courses}

    async def run(self, args, context):
        await self.hq.map()
        newest = [{"property": "Date", "direction": "descending"}]
        soonest = [{"property": "Due", "direction": "ascending"}]
        term, courses, instructors, unread, loops, inbox, lectures, observations, notes, playbook, calendar, course_schema, records = await asyncio.gather(
            self.hq.query("terms", [{"property": "Status", "select": {"equals": "Current"}}], limit=2),
            self.hq.query("courses", [{"property": "Status", "select": {"equals": "Active"}}], limit=40),
            self.hq.query("instructors", limit=100),
            self.hq.query("left_for_you", [{"property": "Status", "select": {"equals": "Unread"}}], sorts=soonest, limit=50),
            self.hq.query("open_loops", [{"property": "Status", "select": {"equals": "Open"}}], sorts=soonest, limit=50),
            self.hq.query("inbox", [{"property": "Status", "select": {"equals": "Unsorted"}}], limit=15),
            self.hq.query("lectures", sorts=newest, limit=8),
            self.hq.query("observations", [{"property": "Status", "select": {"equals": "Active"}}], limit=30),
            self.hq.query("left_for_you", [{"property": "Kind", "select": {"equals": "Study Note"}}], limit=100),
            self.hq.playbook(), self.calendar(context), self.hq.schema("courses"), self.hq.transcript())
        names = {item["id"]: item["title"] for item in instructors[0]}
        active = []
        for course in courses[0]:
            props = course["properties"]
            active.append({"id": course["id"], "code": props.get("Code"), "name": course["title"],
                           "instructors": [names.get(i, i) for i in props.get("Instructor", [])],
                           "summary": props.get("Summary"), "lectures": len(props.get("Lectures", [])),
                           "materials": len(props.get("Materials", [])),
                           **({"exam_date": props["Exam Date"]} if props.get("Exam Date") else {})})
        today = datetime.now(ZoneInfo(context.timezone or "UTC")).date().isoformat()

        def overdue(rows):
            return [{"id": r["id"], "title": r["title"], "due": r["properties"]["Due"]}
                    for r in rows if (r["properties"].get("Due") or today) < today]

        exam_day = {c["id"]: c["exam_date"][:10] for c in active if c.get("exam_date")}

        def off_exam_day(note):
            days = {exam_day[c] for c in note["properties"].get("Course", []) if c in exam_day}
            return days and (note["properties"].get("Due") or "")[:10] not in days

        noted = {course for note in notes[0] for course in note["properties"].get("Course", [])}
        upkeep = {"overdue_left_for_you": overdue(unread[0]), "overdue_open_loops": overdue(loops[0]),
                  "active_courses_without_a_study_note": [c["code"] or c["name"] for c in active if c["id"] not in noted]}
        upkeep["left_for_you_without_a_course"] = [
            {"id": r["id"], "title": r["title"]} for r in unread[0] if not r["properties"].get("Course")]
        upkeep["study_notes_not_due_on_exam_day"] = [
            {"id": n["id"], "title": n["title"], "due": n["properties"].get("Due")}
            for n in notes[0] if n["properties"].get("Status") != "Done" and off_exam_day(n)]
        if "Exam Date" in course_schema:
            upkeep["active_courses_without_an_exam_date"] = [c["code"] or c["name"] for c in active if not c.get("exam_date")]
        transcript = self.transcript(records, active, exam_day, today, upkeep) if records else None
        return _result(status="ok", calendar=calendar, upkeep=upkeep, transcript=transcript, filing_protocol=self.hq.protocol,
                       study_note_playbook=playbook or "Unavailable right now; tell the owner before writing a study note.",
                       term=_brief(term[0]), courses=sorted(active, key=lambda c: c["code"] or ""),
                       left_for_you=_brief(unread[0]), open_loops=_brief(loops[0]), inbox=_brief(inbox[0]),
                       recent_lectures=_brief(lectures[0]), observations=_brief(observations[0]))


class HQListSkill(_HQSkill):
    name = "hq_list"
    read_only = True
    description = (
        "List rows of one Ultron HQ database in Notion with structured filters: lectures, materials, left_for_you, "
        "courses, instructors, terms, journal, observations, open_loops or inbox. Use it to find the right page "
        "before reading or updating it — a course's lectures or past exams, everything still Raw, unread study "
        "notes, active observations — and read each row's one-line summary to choose. Do not use it to read page "
        "contents (use hq_read) or for an at-a-glance status (use hq_overview). Returns JSON rows with page id, "
        "title, summary and properties, newest first, plus next_cursor when more rows exist."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "database": {"type": "string", "enum": list(DATABASES)},
            "course_code": _FIELD_SCHEMA["course_code"],
            "status": {"type": "string", "description": "Exact Status value to match."},
            "state": {"type": "string", "enum": ["Raw", "Cleaned", "Studied"]},
            "kind": {"type": "string", "description": "Exact Kind value to match."},
            "area": {"type": "string", "enum": ["Weakness", "Strength", "Habit", "Instructor", "Exam Pattern"]},
            "since": {"type": "string", "description": "ISO date; only rows dated (or last edited) on or after it."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            "cursor": {"type": "string", "description": "next_cursor from the previous call."},
        },
        "required": ["database"],
        "additionalProperties": False,
    }

    async def run(self, args, context):
        key = args["database"]
        schema = await self.hq.schema(key)
        filters = []
        for argument, prop in (("status", "Status"), ("state", "State"), ("kind", "Kind"), ("area", "Area")):
            if argument in args:
                if prop not in schema:
                    return _result(status="invalid_arguments", reason=f"{key} has no {prop}.")
                filters.append({"property": prop, "select": {"equals": args[argument]}})
        if "course_code" in args:
            course = await self.hq.course(args["course_code"])
            prop = "Course" if "Course" in schema else None
            if key == "courses":
                filters.append({"property": "Code", "rich_text": {"equals": normalize_code(args["course_code"])}})
            elif prop:
                filters.append({"property": prop, "relation": {"contains": course["id"]}})
            else:
                return _result(status="invalid_arguments", reason=f"{key} is not linked to courses.")
        dated = next((p for p in ("Date", "Due", "Last Confirmed", "Start") if p in schema), None)
        if "since" in args:
            filters.append({"property": dated, "date": {"on_or_after": args["since"]}} if dated else
                           {"timestamp": "last_edited_time", "last_edited_time": {"on_or_after": args["since"]}})
        sorts = [{"property": dated, "direction": "descending"}] if dated else [
            {"timestamp": "last_edited_time", "direction": "descending"}]
        rows, cursor = await self.hq.query(key, filters, sorts, args.get("limit", 20), args.get("cursor"))
        return _result(status="ok" if rows else "no_matches", database=key, rows=rows, next_cursor=cursor)


class HQReadSkill(_HQSkill):
    name = "hq_read"
    read_only = True
    description = (
        "Read one Notion page from Ultron HQ as Markdown, with its properties: lecture notes, a cheat sheet, a study "
        "note, a journal entry, the Index. Use it after hq_overview or hq_list gave you the page id, when you need "
        "the actual content — to explain, quiz the owner, read notes aloud, or build a revision pack. Do not use it "
        "to find pages (use hq_list) and do not guess page ids. Long pages come in parts: returns JSON with "
        "properties, text from offset, and next_offset to continue, or null at the end."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "page_id": {"type": "string", "maxLength": 64},
            "offset": {"type": "integer", "minimum": 0, "description": "Character offset; use next_offset from the previous part."},
            "max_chars": {"type": "integer", "minimum": 1000, "maximum": 40000},
        },
        "required": ["page_id"],
        "additionalProperties": False,
    }

    async def run(self, args, context):
        from app.services.notion_hq import row
        offset, size = args.get("offset", 0), args.get("max_chars", 15000)
        page, (text, partial) = await asyncio.gather(self.hq.page(args["page_id"]), self.hq.markdown(args["page_id"]))
        part = text[offset:offset + size]
        return _result(status="ok", page=row(page), database=await self.hq.owning_database(page),
                       text=part, offset=offset, total_chars=len(text),
                       next_offset=offset + size if offset + size < len(text) else None,
                       incomplete=partial or None)


class HQCreateSkill(_HQSkill):
    name = "hq_create"
    own_records = True
    description = (
        "Create a row in one of Ultron HQ's Notion databases, with its page content in Markdown: lecture notes "
        "(lectures), a material (materials), a study note, revision pack or quiz for the owner (left_for_you), a course's grades (transcript), or an "
        "entry in your own office (journal, observations, open_loops, inbox); also courses, instructors and terms "
        "when a new term begins. Use it whenever you take notes, leave the owner something to study, or record your "
        "own work; give a one-line summary where the database has one, and write in English unless the owner asked for Turkish. Do not use it to change an existing row "
        "(use hq_update), and check hq_list first so you do not create a duplicate lecture. Returns JSON with the "
        "new page id and URL, or status exists with the existing lecture's id."
    )
    input_schema = {
        "type": "object",
        "properties": {"database": {"type": "string", "enum": list(WRITABLE), "description": _TAKES}, **_FIELD_SCHEMA},
        "required": ["database", "title"],
        "additionalProperties": False,
    }

    async def run(self, args, context):
        key = args["database"]
        values, refused = await self.values(key, args, context, creating=True)
        if key == "courses":
            # One row per course: writing about a course that is there already changes its row.
            code = args.get("code") or args.get("course_code")
            if not code:
                return _result(status="invalid_arguments", reason="A course row needs its code. Nothing was written.")
            try:
                row = await self.hq.course(code)
            except NotionHQError as exc:
                if exc.code != "unknown_course":
                    raise
                values["Code"] = normalize_code(code)
                refused = [name for name in refused if name != "course_code"]
            else:
                change = {k: v for k, v in args.items() if k not in {"database", "title", "course_code", "code"}}
                return await HQUpdateSkill(self.hq, self.registry).run({**change, "page_id": row["id"]}, context)
        note = key == "left_for_you" and values.get("Kind") == "Study Note"
        if note:
            if "sources" not in args:
                return _result(status="needs_sources", reason="A Study Note needs sources: the ids of the shared "
                    "documents it is written from, or an empty list when there are none. Nothing was written.")
            gaps = [f"{source['id']}: {gap}" for source in args["sources"]
                    if (gap := unread(context, source["id"], source.get("first_page", 1), source.get("last_page")))]
            if gaps:
                return _result(status="source_not_read", unread=gaps, reason=(
                    "Nothing was written: this note would teach from material you have not seen. Read the rest with "
                    f"read_chat_attachment slides=true (up to {MAX_READ_PAGES} pages a call), then write the note from "
                    "all of it."))
        if key == "lectures" and values.get("Course") and values.get("Date"):
            existing, _ = await self.hq.query("lectures", [
                {"property": "Course", "relation": {"contains": values["Course"][0]}},
                {"property": "Date", "date": {"equals": values["Date"]}}], limit=1)
            if existing:
                return _result(status="exists", page=existing[0],
                               hint="Add to it with hq_update (body_mode append) instead of creating another.")
        if key in {"left_for_you", "materials"} and values.get("Course"):
            same, _ = await self.hq.query(key, [
                {"property": "Title", "title": {"equals": args["title"]}},
                {"property": "Course", "relation": {"contains": values["Course"][0]}}], limit=1)
            if same:
                return _result(status="exists", page=same[0],
                               hint="This row is already there. Change it with hq_update instead of creating another.")
        self.hq.check_body(args.get("body", ""))
        if args.get("attachments") and "attachments" not in refused:
            values["Files"] = await self.attach(args, context)
        created, _, warnings = await self.hq.create(key, values, args.get("body", ""))
        if note:
            self.check_later(context, created["id"], created["title"], args["sources"])
        return _result(status="created", database=key, page=created, **({"warnings": warnings} if warnings else {}),
                       **await self.not_saved(key, refused))


class HQUpdateSkill(_HQSkill):
    name = "hq_update"
    own_records = True
    description = (
        "Change an existing row in Ultron HQ's Notion databases: its properties (state, status, summary, topics, "
        "instructor styles) and optionally its Markdown content, appended or replaced. Use it to mark a lecture "
        "Studied, close an open loop, mark a study note Read, add more notes to today's lecture, or record what an "
        "instructor's exam looked like, or enter a score or letter in the transcript. Do not use it for pages outside HQ's databases, which it refuses, or to "
        "create rows (use hq_create); it never deletes child pages. Returns JSON with the updated row."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "page_id": {"type": "string", "maxLength": 64},
            **{k: v for k, v in _FIELD_SCHEMA.items() if k != "body"},
            "body": {"type": "string", "maxLength": 100000, "description": "Content to write into the page. " + _SYNTAX_SHORT},
            "body_mode": {"type": "string", "enum": ["append", "replace"],
                          "description": "append (default) adds below the existing content; replace rewrites it."},
            "corrections": {"type": "array", "minItems": 1, "maxItems": 50,
                            "description": "Fix passages already on the page without rewriting it. Applied before body.",
                            "items": {"type": "object", "additionalProperties": False, "required": ["old_text", "new_text"],
                                      "properties": {
                "old_text": {"type": "string", "minLength": 1, "maxLength": 20000, "description": "Copied exactly from "
                             "hq_read, and long enough to occur only once on the page."},
                "new_text": {"type": "string", "maxLength": 20000, "description": "What takes its place; empty deletes it. "
                             "Text only, no new visuals."}}}},
        },
        "required": ["page_id"],
        "additionalProperties": False,
    }

    async def run(self, args, context):
        page = await self.hq.page(args["page_id"])
        key = await self.hq.owning_database(page)
        if key not in WRITABLE:
            return _result(status="refused", reason="That page is not a row of an HQ database.")
        values, refused = await self.values(key, args, context, creating=False)
        fixes = args.get("corrections") or []
        if refused and not values and not fixes and not args.get("body", "").strip():
            return _result(status="invalid_arguments", reason="Nothing was changed.", **await self.not_saved(key, refused))
        body, warnings = args.get("body", ""), []
        self.hq.check_body(body)
        if args.get("attachments") and "attachments" not in refused:
            values["Files"] = await self.attach(args, context, page)
        updated, _ = await self.hq.update(args["page_id"], key, values)
        if fixes:
            warnings = await self.hq.correct(args["page_id"], fixes)
        if body.strip():
            warnings = warnings + await self.hq.write_body(args["page_id"], body, args.get("body_mode", "append"))
        if fixes or body.strip():
            if key == "left_for_you":
                self.check_later(context, updated["id"], updated["title"], args.get("sources"))
        return _result(status="updated", database=key, page=updated, **({"warnings": warnings} if warnings else {}),
                       **await self.not_saved(key, refused))


class HQFileSkill(_HQSkill):
    name = "hq_file"
    own_records = True
    description = (
        "File a whole working session into Ultron HQ in one call: a batch of entries, each creating a row "
        "(give database and its fields, as hq_create takes them) or changing one (give page_id and its fields, as "
        "hq_update takes them). Use it whenever the owner asks you to note or file something, and at the end of "
        "any session that produced or decided something: the journal entry, every observation about the owner or an "
        "instructor, every open loop to open or close, every study note, quiz or plan for left_for_you, the lecture "
        "or material rows and the course summary, together. Do not use it for reading (hq_overview, hq_list, "
        "hq_read). Each entry succeeds or fails on its own and nothing is deleted. Returns JSON with one result per "
        "entry, in order, and counts of what was created, updated and failed."
    )
    input_schema = {
        "type": "object",
        "properties": {"entries": {
            "type": "array", "minItems": 1, "maxItems": 25,
            "description": "Rows to create (with database) or change (with page_id), in the order to apply them.",
            "items": {"type": "object", "additionalProperties": False, "properties": {
                "database": {"type": "string", "enum": list(WRITABLE), "description": "Create a row here. " + _TAKES},
                "page_id": {"type": "string", "maxLength": 64, "description": "Change this existing row instead."},
                **HQUpdateSkill.input_schema["properties"],
            }},
        }},
        "required": ["entries"],
        "additionalProperties": False,
    }

    def __init__(self, hq, registry=None):
        super().__init__(hq, registry)
        self.creator, self.updater = HQCreateSkill(hq, registry), HQUpdateSkill(hq, registry)

    async def run(self, args, context):
        results = []
        for entry in args["entries"]:
            if "database" not in entry and "page_id" not in entry:
                results.append({"status": "invalid_arguments",
                                "reason": "Give database to create a row or page_id to change one."})
                continue
            if "page_id" in entry and "database" in entry:
                # The page already says which database it is in; the name only repeats it.
                entry = {k: v for k, v in entry.items() if k != "database"}
            if "database" in entry and not entry.get("title"):
                results.append({"status": "invalid_arguments", "reason": "A new row needs a title."})
                continue
            target = self.creator if "database" in entry else self.updater
            try:
                results.append(json.loads(await target.run(entry, context)))
            except NotionHQError as error:
                results.append({"status": "error", "code": error.code, "message": error.message})
        counts = {state: sum(r["status"] == state for r in results) for state in ("created", "updated", "exists")}
        failed = len(results) - sum(counts.values())
        lost = sum(bool(r.get("not_saved")) for r in results)
        return _result(status="ok" if not failed and not lost else "partial", **counts, failed=failed,
                       **({"saved_without_some_fields": lost} if lost else {}), results=results,
                       **({"hint": "Everything counted as created or updated is saved. Send again only the failed entries."}
                          if failed else {}))


def hq_skills(hq, registry=None):
    return [HQOverviewSkill(hq, registry), HQListSkill(hq), HQReadSkill(hq), HQCreateSkill(hq, registry),
            HQUpdateSkill(hq, registry), HQFileSkill(hq, registry)]
