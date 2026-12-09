// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import com.speda.heartbreaker.i18n.En
import com.speda.heartbreaker.i18n.Tr
import org.junit.Assert.assertEquals
import org.junit.Test

class ToolStatusTest {

    @Test
    fun humanizeToolName_matches_backend_phrasing() {
        // Same cases as tests/test_tool_labels.py — the three ports must agree.
        assertEquals("List task lists", ToolStatus.humanizeToolName("tasks_list_lists"))
        assertEquals("Create task", ToolStatus.humanizeToolName("tasks_create"))
        assertEquals("List tasks", ToolStatus.humanizeToolName("tasks_list"))
        assertEquals("Clear completed tasks", ToolStatus.humanizeToolName("tasks_clear_completed"))
        assertEquals("Respond to event", ToolStatus.humanizeToolName("calendar_respond_to_event"))
        assertEquals("Search repositories", ToolStatus.humanizeToolName("searchRepositories"))
        assertEquals("Calendar freebusy", ToolStatus.humanizeToolName("calendar_freebusy"))
    }

    @Test
    fun formatToolName_strips_mcp_framing_and_phrases_verb_first() {
        assertEquals("List task lists", ToolStatus.formatToolName("mcp_google_tasks_tasks_list_lists_0a2cf2f17a"))
        assertEquals("List tasks", ToolStatus.formatToolName("mcp_google_tasks_tasks_list_1e78403006"))
        assertEquals("Search gmail", ToolStatus.formatToolName("mcp_google_gmail_gmail_search_abcdef1234"))
        assertEquals("Brave web search", ToolStatus.formatToolName("mcp_brave_search_brave_web_search_abcdef0123"))
        assertEquals("List issues", ToolStatus.formatToolName("mcp__github__list_issues"))
        assertEquals("Lookup memory", ToolStatus.formatToolName("memory_lookup"))
    }

    @Test
    fun displayName_prefers_backend_label() {
        val wire = "mcp_google_tasks_tasks_create_0a2cf2f17a"
        assertEquals("Add a task", ToolStatus.displayName(ToolBadge(id = "1", name = wire, displayName = "Add a task")))
        assertEquals("Create task", ToolStatus.displayName(ToolBadge(id = "1", name = wire)))
    }

    @Test
    fun statusLabel_uses_display_name_for_mcp_tools() {
        val tool = ToolBadge(id = "1", name = "mcp_google_tasks_tasks_list_1e78403006", displayName = "List tasks")
        assertEquals("List tasks…", ToolStatus.statusLabel(tool, En))
        assertEquals("List tasks…", ToolStatus.statusLabel(tool, Tr))
    }
}
