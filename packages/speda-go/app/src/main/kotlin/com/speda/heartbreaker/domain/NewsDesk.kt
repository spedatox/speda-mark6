// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/** The news desk's data (app/news/desk.py). The desktop's twin is lib/news.ts. */
@Serializable
data class NewsDesk(
    val today: String,
    val writing: Boolean = false,
    val failed: Boolean = false,
    val edition: NewsEdition? = null,
    val topics: List<FollowedTopic> = emptyList(),
    val muted: List<FollowedTopic> = emptyList(),
)

@Serializable
data class NewsEdition(
    val id: Int,
    val day: String,
    val language: String,
    @SerialName("headline_count") val headlineCount: Int = 0,
    val stories: List<NewsStory> = emptyList(),
)

@Serializable
data class NewsStory(
    val id: Int,
    val take: String,
    val sub: String = "",
    val headline: String,
    val subject: String,
    val section: String = "",
    val say: String,
    val at: String,
    val sources: List<NewsSource> = emptyList(),
    val facts: List<NewsFact> = emptyList(),
    val developments: List<NewsStep> = emptyList(),
    @SerialName("item_ids") val itemIds: List<Int> = emptyList(),
    @SerialName("topic_id") val topicId: Int? = null,
    val muted: Boolean = false,
)

@Serializable data class NewsSource(val outlet: String, val url: String? = null)
@Serializable data class NewsFact(val text: String, val outlets: List<String> = emptyList())
@Serializable data class NewsStep(val at: String, val text: String)
@Serializable data class FollowedTopic(val id: Int, val name: String, val new: Int = 0)
@Serializable data class NewsTopic(val id: Int, val name: String, val items: List<NewsReport> = emptyList())

@Serializable
data class NewsReport(
    val id: Int,
    val note: String,
    val title: String,
    val outlet: String,
    val url: String,
    val at: String,
    val changed: Boolean = false,
    val new: Boolean = false,
)

@Serializable
data class NewsHeadline(val id: Int, val title: String, val url: String, val outlet: String, val at: String)

/** "today 07:00", "yesterday 17:00", "Friday 11:11", then a plain date. */
fun newsTime(iso: String, turkish: Boolean, now: ZonedDateTime = ZonedDateTime.now()): String {
    val at = runCatching { OffsetDateTime.parse(iso).atZoneSameInstant(now.zone) }.getOrNull() ?: return ""
    val locale = if (turkish) Locale.forLanguageTag("tr") else Locale.UK
    val days = ChronoUnit.DAYS.between(at.toLocalDate(), now.toLocalDate())
    val day = when {
        days == 0L -> if (turkish) "bugün" else "today"
        days == 1L -> if (turkish) "dün" else "yesterday"
        days in 2L..5L -> at.format(DateTimeFormatter.ofPattern("EEEE", locale)).let { if (turkish) it.lowercase(locale) else it }
        else -> at.format(DateTimeFormatter.ofPattern("d MMMM", locale))
    }
    return "$day ${at.format(DateTimeFormatter.ofPattern(if (turkish) "HH.mm" else "HH:mm"))}"
}

fun newsDay(day: String, turkish: Boolean): String = runCatching {
    LocalDate.parse(day).format(DateTimeFormatter.ofPattern("d MMMM EEEE", if (turkish) Locale.forLanguageTag("tr") else Locale.UK))
}.getOrDefault(day)

/** The page's own topics, in page order. */
fun newsSections(stories: List<NewsStory>): List<String> = stories.map { it.section }.filter { it.isNotBlank() }.distinct()

/** What Friday reads aloud: each line, then what they have to say about it. */
fun newsScript(edition: NewsEdition): String =
    edition.stories.filterNot { it.muted }.joinToString("\n\n") { "${it.take} ${it.sub.ifBlank { it.say }}" }

/** The owner's question, quoting the story it is about. */
fun newsQuestion(question: String, story: NewsStory): String {
    val links = story.sources.filter { it.url != null }.take(4)
        .joinToString(", ") { "[${it.outlet}](${it.url!!.replace("(", "%28").replace(")", "%29")})" }
    val quote = listOf("**${story.headline}**", story.take, links).filter { it.isNotEmpty() }.joinToString("\n")
    return withQuotes(listOf(quote), question.trim())
}
