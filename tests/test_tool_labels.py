import pytest

from app.core.tool_labels import humanize_tool_name, mcp_display_name


@pytest.mark.parametrize("raw,expected", [
    ("tasks_list_lists", "List task lists"),
    ("tasks_create", "Create task"),
    ("tasks_list", "List tasks"),
    ("tasks_create_list", "Create task list"),
    ("tasks_clear_completed", "Clear completed tasks"),
    ("calendar_list_events", "List calendar events"),
    ("calendar_respond_to_event", "Respond to event"),
    ("gmail_search", "Search gmail"),
    ("contacts_search", "Search contacts"),
    ("create_issue", "Create issue"),
    ("searchRepositories", "Search repositories"),
    ("run_command", "Run command"),
    ("calendar_freebusy", "Calendar freebusy"),
    ("Task", "Task"),
])
def test_humanize_tool_name(raw, expected):
    assert humanize_tool_name(raw) == expected


def test_mcp_title_wins_over_heuristic():
    assert mcp_display_name("tasks_list", {"title": "Browse my tasks"}) == "Browse my tasks"
    assert mcp_display_name("tasks_list", {"annotations": {"title": "Browse"}}) == "Browse"
    assert mcp_display_name("tasks_list", {"annotations": {"readOnlyHint": True}}) == "List tasks"


def test_registry_display_name_hides_wire_identity():
    from app.core.registry import CapabilityRegistry
    registry = CapabilityRegistry.__new__(CapabilityRegistry)
    wire = "mcp_google_tasks_tasks_list_lists_0a2cf2f17a"
    registry._mcp_original_names = {wire: "tasks_list_lists"}
    registry._mcp_definitions = {wire: {"name": "tasks_list_lists"}}
    assert registry.display_name(wire) == "List task lists"
    assert registry.display_name("run_command") == "Run command"
