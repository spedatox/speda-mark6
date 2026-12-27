// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

/**
 * What the owner quoted in front of their own words: chat excerpts or a news story.
 * It travels inside the message, and the server's memory knows the first line
 * (memory_query.py), so quoted text is never taken as the owner's own statement.
 * The desktop's twin is lib/replyQuote.ts.
 */
const val REPLY_CONTEXT = "Reply context (selected chat excerpts):"

data class QuotePart(val text: String, val bold: Boolean = false, val url: String? = null)

/** [text] is the owner's own words; [prefix] is everything before them, so an edit can keep the quote. */
data class QuotedMessage(val quotes: List<List<List<QuotePart>>>, val text: String, val prefix: String)

fun withQuotes(quotes: List<String>, text: String): String =
    if (quotes.isEmpty()) text else
        "$REPLY_CONTEXT\n" + quotes.joinToString("\n\n") { q -> q.split("\n").joinToString("\n") { "> $it" } } + "\n\n$text"

fun readQuotes(content: String): QuotedMessage {
    if (!content.startsWith("$REPLY_CONTEXT\n")) return QuotedMessage(emptyList(), content, "")
    val lines = content.split("\n")
    val quotes = mutableListOf<MutableList<List<QuotePart>>>()
    var open = false
    var i = 1
    while (i < lines.size) {
        val line = lines[i]
        if (line.startsWith(">")) {
            if (!open) { quotes += mutableListOf<List<QuotePart>>(); open = true }
            line.drop(1).trim().takeIf { it.isNotEmpty() }?.let { quotes.last() += quoteParts(it) }
        } else if (line.isBlank()) open = false
        else break
        i++
    }
    val text = lines.drop(i).joinToString("\n")
    return QuotedMessage(quotes.filter { it.isNotEmpty() }, text, content.dropLast(text.length))
}

/** Bold and web links are the only marks a quote carries. */
private val MARKS = Regex("""\*\*(.+?)\*\*|\[([^\]]+)\]\((https?://[^\s)]+)\)""")

private fun quoteParts(line: String): List<QuotePart> = buildList {
    var at = 0
    for (m in MARKS.findAll(line)) {
        if (m.range.first > at) add(QuotePart(line.substring(at, m.range.first)))
        val (bold, name, url) = m.destructured
        add(if (bold.isNotEmpty()) QuotePart(bold, bold = true) else QuotePart(name, url = url))
        at = m.range.last + 1
    }
    if (at < line.length) add(QuotePart(line.substring(at)))
}
