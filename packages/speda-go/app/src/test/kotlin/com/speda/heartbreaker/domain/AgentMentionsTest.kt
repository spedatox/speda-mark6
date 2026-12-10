// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The phone half of the @mention parity contract. `fixtures/agent_mentions_v1.json`
 * is also checked by heartbreaker `tests/agent-mentions-fixture.test.cjs`, so a
 * mention is recognised, offered and placed the same way on both clients.
 */
class AgentMentionsTest {

    @Serializable
    private data class Range(val start: Int, val end: Int, val query: String)

    @Serializable
    private data class QueryCase(val text: String, val start: Int, val end: Int, val expect: Range? = null)

    @Serializable
    private data class ChoiceCase(val query: String, val members: List<String>? = null, val expect: List<String>)

    @Serializable
    private data class Found(val start: Int, val end: Int, val text: String, val agentId: String)

    @Serializable
    private data class MentionCase(val text: String, val expect: List<Found>)

    @Serializable
    private data class Fixture(
        val version: Int,
        val queries: List<QueryCase>,
        val choices: List<ChoiceCase>,
        val mentions: List<MentionCase>,
    )

    private val fixture: Fixture = Json { ignoreUnknownKeys = true }
        .decodeFromString(javaClass.classLoader!!.getResource("fixtures/agent_mentions_v1.json")!!.readText())

    @Test
    fun `the picker opens exactly where the desktop's does`() {
        fixture.queries.forEach { c ->
            val got = mentionQueryAt(c.text, c.start, c.end)?.let { Range(it.start, it.end, it.query) }
            assertEquals("${c.text} @${c.start}-${c.end}", c.expect, got)
        }
    }

    @Test
    fun `the roster offered matches the desktop's`() {
        fixture.choices.forEach { c ->
            assertEquals("${c.query} in ${c.members}", c.expect, mentionChoices(c.query, c.members))
        }
    }

    @Test
    fun `mentions are recognised at the same positions`() {
        fixture.mentions.forEach { c ->
            val got = findAgentMentions(c.text).map { Found(it.start, it.end, it.text, it.agentId) }
            assertEquals(c.text, c.expect, got)
        }
    }

    @Test
    fun `choosing replaces the whole queried word and adds one space`() {
        val text = "Please @Ul explain"
        val query = mentionQueryAt(text, 10)!!
        assertEquals("Please @Ultron explain" to 15, applyMention(text, query, "ultron"))

        val atEnd = "hey @fr"
        assertEquals("hey @Friday " to 12, applyMention(atEnd, mentionQueryAt(atEnd, 7)!!, "friday"))
    }

    @Test
    fun `a chosen name is recognised again as a mention`() {
        val (text, _) = applyMention("@op", mentionQueryAt("@op", 3)!!, "optimus")
        assertEquals(listOf("optimus"), findAgentMentions(text).map { it.agentId })
    }
}
