// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import com.speda.heartbreaker.designsystem.brand.Brands

/**
 * @mentions — a line-for-line port of heartbreaker `lib/agentMentions.ts`.
 *
 * A mention is ordinary `@Name` text on the wire; the backend routes it, and the
 * clients only recognise it to draw it as a chip and to offer the roster while
 * the owner is typing one. `fixtures/agent_mentions_v1.json` holds the cases both
 * clients are tested against, so the two parsers cannot drift.
 *
 * The patterns are written to behave like the JavaScript ones: `\b` there is
 * ASCII-only, so the word boundary here is spelled out rather than borrowed from
 * Java's, and the end anchor is `\z` because Java's `$` also matches before a
 * final newline.
 */

fun mentionAgentId(id: String): String = canonicalRoomAgent(id.lowercase())

fun mentionAgentName(id: String): String = Brands.BRANDS[id]?.name ?: id

val MENTION_AGENTS: List<String> = Brands.ROSTER.map(::mentionAgentId)

data class AgentMention(val start: Int, val end: Int, val text: String, val agentId: String)

data class MentionQuery(val start: Int, val end: Int, val query: String)

private val MENTION = Regex(
    "(?:^|\\s)@(speda|ultron|sentinel|friday|nightcrawler|scourge|atomix|optimus|orion)(?![A-Za-z0-9_])",
    RegexOption.IGNORE_CASE,
)
private val QUERY_BEFORE = Regex("(?:^|\\s)@([a-z]*)\\z", RegexOption.IGNORE_CASE)
private val QUERY_AFTER = Regex("^[a-z]*", RegexOption.IGNORE_CASE)

/** Match transport mentions without treating email addresses or longer names as agents. */
fun findAgentMentions(text: String): List<AgentMention> = MENTION.findAll(text).map { m ->
    val at = m.range.first + m.value.indexOf('@')
    val name = m.groupValues[1]
    AgentMention(start = at, end = m.range.last + 1, text = "@$name", agentId = mentionAgentId(name))
}.toList()

/** Only a collapsed caret at an @word opens the picker; a selection and emails do not. */
fun mentionQueryAt(text: String, start: Int, end: Int = start): MentionQuery? {
    if (start != end || start < 0 || start > text.length) return null
    val m = QUERY_BEFORE.find(text.substring(0, start)) ?: return null
    val typed = m.groupValues[1]
    val rest = QUERY_AFTER.find(text.substring(start))?.value?.length ?: 0
    return MentionQuery(start = start - typed.length - 1, end = start + rest, query = typed.lowercase())
}

/** The roster the picker offers for [query], limited to the room's live members
 *  when there is a room. Friday answers to her old name as well. */
fun mentionChoices(query: String, members: List<String>? = null): List<String> {
    val allowed = members?.map(::mentionAgentId)
    return MENTION_AGENTS.filter { id ->
        (allowed == null || id in allowed) &&
            (mentionAgentName(id).lowercase().startsWith(query) || id.startsWith(query) ||
                (id == "friday" && "nightcrawler".startsWith(query)))
    }
}

/** The draft after choosing [agentId] for [query]: the whole queried word is
 *  replaced, a space follows unless one is already there, and the caret lands
 *  after it. Returns the new text and caret. */
fun applyMention(text: String, query: MentionQuery, agentId: String): Pair<String, Int> {
    val mention = "@${mentionAgentName(agentId)}"
    val hasSpace = text.getOrNull(query.end) == ' '
    val next = text.substring(0, query.start) + mention + (if (hasSpace) "" else " ") + text.substring(query.end)
    return next to (query.start + mention.length + 1)
}
