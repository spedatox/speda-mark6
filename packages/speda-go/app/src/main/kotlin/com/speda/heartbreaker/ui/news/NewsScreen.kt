// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.news

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.selection.selectable
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.layout.layout
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.LineBreak
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.VoiceSpeaker
import com.speda.heartbreaker.designsystem.brand.AgentMark
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.theme.hbCorner
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.NewsDesk
import com.speda.heartbreaker.domain.NewsHeadline
import com.speda.heartbreaker.domain.NewsStory
import com.speda.heartbreaker.domain.NewsTopic
import com.speda.heartbreaker.domain.newsDay
import com.speda.heartbreaker.domain.newsQuestion
import com.speda.heartbreaker.domain.newsSections
import com.speda.heartbreaker.domain.newsScript
import com.speda.heartbreaker.domain.newsTime
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.NumberFormat
import java.util.Locale

const val NEWS_AGENT = "nightcrawler"

/** The desk as last read. Held by the shell: the drawer shows its followed topics. */
@Stable
class NewsDeskState(private val api: IgorApi, val config: AppConfig) {
    var desk by mutableStateOf<NewsDesk?>(null)
        private set
    var offline by mutableStateOf(false)
        private set

    suspend fun reload() {
        val next = api.fetchNewsDesk(config)
        if (next != null) desk = next
        offline = next == null
    }
}

@Composable
fun rememberNewsDesk(api: IgorApi, apiBase: String, apiKey: String): NewsDeskState {
    val state = remember(api, apiBase, apiKey) { NewsDeskState(api, AppConfig(apiBase, apiKey, NEWS_AGENT)) }
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(state, owner) {
        owner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                state.reload()
                delay(if (state.desk?.writing == true) 5_000 else 60_000)
            }
        }
    }
    return state
}

/**
 * The news desk — Friday's front page, ported from the desktop's NewsDesk.tsx.
 *
 * Friday's line on a story IS its headline here; the newspapers' own wording
 * only appears once a story is open, which takes the whole screen. The page is
 * finite on purpose: a lead, a few more, and an end.
 */
@Composable
fun NewsScreen(
    news: NewsDeskState,
    api: IgorApi,
    audioSessionId: Int,
    turkish: Boolean,
    /** A followed topic the drawer opened, or null for the front page. */
    topicId: Int?,
    onTopic: (Int?) -> Unit,
    onMenu: () -> Unit,
    onAsk: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val t = LocalStrings.current.news
    val scope = rememberCoroutineScope()
    val config = news.config
    val desk = news.desk
    val edition = desk?.edition
    var picked by remember(edition?.id) { mutableStateOf<Int?>(null) }
    var rest by remember { mutableStateOf(false) }
    var section by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    val pageScroll = rememberLazyListState()
    LaunchedEffect(news) { news.reload() }
    val open = edition?.stories?.firstOrNull { it.id == picked }

    fun act(work: suspend () -> Boolean) {
        scope.launch { failed = !work(); news.reload() }
    }

    when {
        topicId != null -> {
            BackHandler { onTopic(null) }
            TopicPage(topicId, news, api, turkish, modifier, onBack = { onTopic(null) }) {
                onTopic(null); act { api.dropNewsTopic(config, topicId) }
            }
        }
        open != null && edition != null -> {
            BackHandler { picked = null }
            StoryPage(
                open, turkish, failed, modifier,
                onBack = { picked = null },
                onFollow = {
                    act {
                        if (open.topicId != null && !open.muted) api.dropNewsTopic(config, open.topicId)
                        else api.markNewsStory(config, edition.id, open.id, muted = false)
                    }
                },
                onMute = {
                    act {
                        if (open.muted && open.topicId != null) api.dropNewsTopic(config, open.topicId)
                        else api.markNewsStory(config, edition.id, open.id, muted = true)
                    }
                },
                onAsk = { onAsk(newsQuestion(it, open)) },
            )
        }
        else -> Column(modifier.fillMaxSize()) {
            Row(
                Modifier.fillMaxWidth().padding(start = 8.dp, end = 20.dp, top = 10.dp, bottom = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(
                    Modifier.size(44.dp).semantics { contentDescription = t.menu }.clickable(onClick = onMenu),
                    contentAlignment = Alignment.Center,
                ) { HbGlyphs.Menu(LocalHbPalette.current.iconBright, 20.dp) }
                Spacer(Modifier.width(4.dp))
                Words(t.title, 21.sp, FontWeight.SemiBold, Modifier.weight(1f))
                if (edition != null && edition.stories.isNotEmpty()) Listen(news, api, audioSessionId)
            }
            when {
                rest && desk != null -> {
                    BackHandler { rest = false }
                    RestPage(desk, config, api, turkish, onBack = { rest = false }) { id -> act { api.dropNewsTopic(config, id) } }
                }
                edition == null -> Empty(desk, news.offline, failed) { act { api.writeNewsEdition(config) } }
                else -> FrontPage(desk, turkish, pageScroll, section, onSection = { section = it }, onOpen = { picked = it }, onRest = { rest = true })
            }
        }
    }
}

/* ── Pieces ───────────────────────────────────────────────────────────────── */

@Composable
private fun Words(
    text: String, size: TextUnit, weight: FontWeight = FontWeight.Normal, modifier: Modifier = Modifier,
    color: Color = LocalHbPalette.current.text, line: Double = 1.4, spacing: TextUnit = 0.em, balanced: Boolean = false,
) = HbText(
    text, modifier,
    HbType.read.copy(
        fontSize = size, fontWeight = weight, lineHeight = line.em, letterSpacing = spacing,
        lineBreak = if (balanced) LineBreak.Heading else LineBreak.Simple,
    ), color,
)

@Composable
private fun Meta(text: String, modifier: Modifier = Modifier) =
    Words(text, 13.5.sp, modifier = modifier, color = LocalHbPalette.current.textFaint)

/** The one filled control of the page: white in Modern, the accent elsewhere. */
@Composable
private fun solid(): Pair<Color, Color> {
    val palette = LocalHbPalette.current
    return if (Look.plain) Tone.white to palette.petrol else palette.accentBright to palette.void
}

@Composable
private fun Pill(label: String, quiet: Boolean = false, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Box(
        Modifier.clip(hbPill()).background(if (quiet) Color.Transparent else palette.glassTintHi)
            .clickable(onClick = onClick).heightIn(min = 40.dp).padding(horizontal = 15.dp, vertical = 9.dp),
        contentAlignment = Alignment.Center,
    ) { Words(label, 14.sp, FontWeight.SemiBold, color = if (quiet) palette.textDim else palette.text) }
}

/** One topic at a time; tapping the chosen one again shows everything. */
@Composable
private fun Filter(options: List<Pair<String, String>>, value: String?, onChange: (String?) -> Unit) {
    val t = LocalStrings.current.news
    val palette = LocalHbPalette.current
    // The row runs past the page's margins, so it scrolls off the screen's edge.
    val bleed = Modifier.layout { measurable, constraints ->
        val margin = 20.dp.roundToPx()
        val row = measurable.measure(constraints.copy(minWidth = constraints.maxWidth + 2 * margin, maxWidth = constraints.maxWidth + 2 * margin))
        layout(constraints.maxWidth, row.height) { row.place(-margin, 0) }
    }
    Row(bleed.horizontalScroll(rememberScrollState()).padding(start = 6.dp, end = 6.dp, bottom = 14.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        (listOf<Pair<String?, String>>(null to t.all) + options).forEach { (id, name) ->
            val on = id == value
            Box(
                Modifier.clip(hbPill()).background(if (on) palette.glassTintHi else Color.Transparent)
                    .selectable(selected = on, role = Role.Button) { onChange(if (on) null else id) }
                    .heightIn(min = 40.dp).padding(horizontal = 14.dp),
                contentAlignment = Alignment.Center,
            ) { Words(name, 14.5.sp, FontWeight.SemiBold, color = if (on) palette.text else palette.textDim) }
        }
    }
}

@Composable
private fun Back(label: String, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier.clip(hbCorner(12.dp)).clickable(onClick = onClick).heightIn(min = 44.dp).padding(end = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        HbGlyphs.ChevronLeft(palette.textDim, 18.dp)
        Words(label, 15.sp, FontWeight.SemiBold, color = palette.textDim)
    }
}

@Composable
private fun Rule() = Box(Modifier.fillMaxWidth().height(1.dp).background(LocalHbPalette.current.line))

/** Friday reads the page aloud; pressing again, or leaving, stops them. */
@Composable
private fun Listen(news: NewsDeskState, api: IgorApi, audioSessionId: Int) {
    val t = LocalStrings.current.news
    val scope = rememberCoroutineScope()
    var speaker by remember { mutableStateOf<VoiceSpeaker?>(null) }
    DisposableEffect(Unit) { onDispose { speaker?.stop() } }
    val (fill, ink) = solid()
    val on = speaker != null
    Row(
        Modifier.clip(hbPill()).background(fill).clickable {
            val current = speaker
            if (current != null) { speaker = null; current.stop(); return@clickable }
            val edition = news.desk?.edition ?: return@clickable
            var mine: VoiceSpeaker? = null
            mine = VoiceSpeaker(api, news.config, NEWS_AGENT, scope, audioSessionId) { state ->
                if (state == VoiceSpeaker.State.IDLE && speaker === mine) speaker = null
            }
            speaker = mine
            mine.feed(newsScript(edition))
            mine.finish()
        }.heightIn(min = 40.dp).padding(start = 14.dp, end = 17.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(9.dp),
    ) {
        if (on) HbGlyphs.Halt(ink, 15.dp) else HbGlyphs.Play(ink, 15.dp)
        Words(if (on) t.stop else t.listen, 15.sp, FontWeight.SemiBold, color = ink)
    }
}

@Composable
private fun Empty(desk: NewsDesk?, offline: Boolean, failed: Boolean, onWrite: () -> Unit) {
    val t = LocalStrings.current.news
    val palette = LocalHbPalette.current
    Column(
        Modifier.fillMaxSize().padding(28.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically), horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Words(
            when {
                desk == null -> if (offline) t.offline else t.loading
                desk.writing -> t.writing
                desk.failed -> t.failed
                else -> t.none
            }, 17.sp, color = palette.textDim,
        )
        if (desk != null && !desk.writing) Pill(t.writeNow, onClick = onWrite)
        if (failed) Meta(t.actionFailed)
    }
}

@Composable
private fun FrontPage(
    desk: NewsDesk, turkish: Boolean, scroll: LazyListState, wanted: String?, onSection: (String?) -> Unit,
    onOpen: (Int) -> Unit, onRest: () -> Unit,
) {
    val t = LocalStrings.current.news
    val palette = LocalHbPalette.current
    val edition = desk.edition ?: return
    val stories = edition.stories.filterNot { it.muted }
    val sections = newsSections(stories)
    val section = wanted?.takeIf { it in sections }
    val shown = if (section == null) stories else stories.filter { it.section == section }
    fun sources(s: NewsStory) = "${t.sources(s.sources.size)}, ${newsTime(s.at, turkish)}"
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 20.dp), state = scroll) {
        if (sections.size > 1) item { Filter(sections.map { it to it }, section, onSection) }
        itemsIndexed(shown, key = { _, s -> s.id }) { index, s ->
            if (index == 0) {
                Column(Modifier.fillMaxWidth().clickable { onOpen(s.id) }.padding(bottom = 22.dp)) {
                    Words(s.take, 34.sp, FontWeight.Bold, line = 1.06, spacing = if (Look.plain) (-0.025).em else 0.em, balanced = true)
                    if (s.sub.isNotBlank()) Words(s.sub, 16.sp, modifier = Modifier.padding(top = 14.dp), color = palette.textDim, line = 1.5)
                    Meta(listOf(s.section, sources(s)).filter { it.isNotBlank() }.joinToString(", "), Modifier.padding(top = 12.dp))
                }
            } else {
                if (index > 1) Rule()
                Column(Modifier.fillMaxWidth().clickable { onOpen(s.id) }.padding(vertical = 14.dp)) {
                    Words(s.take, 18.sp, FontWeight.SemiBold, line = 1.28)
                    BasicText(
                        buildAnnotatedString {
                            withStyle(SpanStyle(color = palette.text)) { append(s.section) }
                            append(" ${sources(s)}")
                        },
                        Modifier.padding(top = 3.dp),
                        style = HbType.read.copy(fontSize = 13.5.sp, lineHeight = 1.4.em, color = palette.textFaint),
                    )
                }
            }
        }
        item {
            val all = NumberFormat.getIntegerInstance(if (turkish) Locale.forLanguageTag("tr") else Locale.UK).format(edition.headlineCount)
            Column(Modifier.padding(top = 18.dp, bottom = 24.dp)) {
                val from = if (edition.day != desk.today) "${t.fromDay(newsDay(edition.day, turkish))} " else ""
                Words(from + if (desk.writing) t.writing else t.end(stories.size, all), 14.5.sp, color = palette.textDim)
                Box(Modifier.clickable(onClick = onRest).heightIn(min = 44.dp), contentAlignment = Alignment.CenterStart) {
                    Words(t.rest, 14.5.sp, FontWeight.SemiBold)
                }
            }
        }
    }
}

@Composable
private fun StoryPage(
    story: NewsStory, turkish: Boolean, failed: Boolean, modifier: Modifier,
    onBack: () -> Unit, onFollow: () -> Unit, onMute: () -> Unit, onAsk: (String) -> Unit,
) {
    val t = LocalStrings.current.news
    val palette = LocalHbPalette.current
    Column(modifier.fillMaxSize()) {
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp)) {
            Back(t.title, onBack)
            Words(story.headline, 25.sp, FontWeight.SemiBold, Modifier.padding(top = 8.dp), line = 1.25, balanced = true)
            BasicText(outlets(story), Modifier.padding(top = 6.dp, bottom = 16.dp),
                style = HbType.read.copy(fontSize = 13.5.sp, lineHeight = 1.5.em, color = palette.textFaint))
            Row(Modifier.padding(bottom = 22.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                AgentMark(agentId = NEWS_AGENT, color = palette.accent, size = 20.dp, modifier = Modifier.padding(top = 2.dp))
                Words(story.say, 16.sp, line = 1.5)
            }
            if (story.facts.isNotEmpty()) {
                Words(t.known, 14.sp, FontWeight.SemiBold, Modifier.padding(bottom = 8.dp), palette.textDim)
                story.facts.forEach { fact ->
                    BasicText(
                        buildAnnotatedString {
                            append(fact.text)
                            withStyle(SpanStyle(color = palette.textFaint, fontSize = 13.5.sp)) { append(" ${fact.outlets.joinToString(", ")}") }
                        },
                        Modifier.padding(bottom = 11.dp), style = HbType.read.copy(lineHeight = 1.42.em, color = palette.text),
                    )
                }
            }
            if (story.developments.isNotEmpty()) {
                Words(t.unfolded, 14.sp, FontWeight.SemiBold, Modifier.padding(top = 9.dp, bottom = 8.dp), palette.textDim)
                story.developments.forEach { step ->
                    Row(Modifier.padding(bottom = 5.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Words(newsTime(step.at, turkish), 14.5.sp, modifier = Modifier.width(112.dp), color = palette.textFaint)
                        Words(step.text, 14.5.sp, modifier = Modifier.weight(1f))
                    }
                }
            }
        }
        if (failed || story.muted) {
            Words(if (failed) t.actionFailed else t.mutedNote(story.subject), 14.5.sp,
                modifier = Modifier.padding(start = 20.dp, end = 20.dp, bottom = 10.dp), color = palette.textDim)
        }
        Row(Modifier.padding(start = 20.dp, end = 20.dp, bottom = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (!story.muted) Pill(if (story.topicId != null) t.following else t.follow, onClick = onFollow)
            Pill(if (story.muted) t.undo else t.mute, quiet = !story.muted, onClick = onMute)
        }
        AskBox(onAsk)
    }
}

@Composable
private fun outlets(story: NewsStory): AnnotatedString = buildAnnotatedString {
    story.sources.forEachIndexed { i, source ->
        if (i > 0) append(", ")
        val url = source.url
        if (url == null) append(source.outlet) else withLink(LinkAnnotation.Url(url)) { append(source.outlet) }
    }
}

@Composable
private fun AskBox(onAsk: (String) -> Unit) {
    val t = LocalStrings.current.news
    val palette = LocalHbPalette.current
    val (fill, ink) = solid()
    var question by remember { mutableStateOf("") }
    val send = { if (question.isNotBlank()) onAsk(question) }
    Row(
        Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, bottom = 10.dp).clip(hbCorner(22.dp)).background(palette.bgInput)
            .padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        BasicTextField(
            question, { question = it }, Modifier.weight(1f),
            textStyle = HbType.read.copy(fontSize = 16.sp, lineHeight = 1.4.em).merge(TextStyle(color = palette.text)),
            cursorBrush = SolidColor(palette.accentBright), maxLines = 4,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send), keyboardActions = KeyboardActions(onSend = { send() }),
            decorationBox = { inner -> Box { if (question.isEmpty()) Words(t.ask, 16.sp, color = palette.textDim); inner() } },
        )
        Box(
            Modifier.size(40.dp).clip(hbCorner(12.dp)).background(fill).semantics { contentDescription = t.send }.clickable(onClick = send),
            contentAlignment = Alignment.Center,
        ) { HbGlyphs.ArrowUp(ink, 16.dp) }
    }
}

@Composable
private fun TopicPage(
    id: Int, news: NewsDeskState, api: IgorApi, turkish: Boolean, modifier: Modifier, onBack: () -> Unit, onDrop: () -> Unit,
) {
    val t = LocalStrings.current.news
    val palette = LocalHbPalette.current
    val links = LocalUriHandler.current
    var topic by remember(id) { mutableStateOf<NewsTopic?>(null) }
    var failed by remember(id) { mutableStateOf(false) }
    LaunchedEffect(id) {
        topic = api.fetchNewsTopic(news.config, id)
        failed = topic == null
        if (topic != null && api.markNewsTopicSeen(news.config, id)) news.reload()
    }
    Column(modifier.fillMaxSize()) {
        LazyColumn(Modifier.weight(1f).padding(horizontal = 20.dp)) {
            item {
                Spacer(Modifier.height(8.dp))
                Back(t.title, onBack)
                Words(topic?.name ?: if (failed) t.offline else t.loading, 25.sp, FontWeight.SemiBold, Modifier.padding(top = 8.dp), line = 1.25)
                topic?.let { Meta(if (it.items.isEmpty()) t.quiet else t.unfolded, Modifier.padding(top = 6.dp, bottom = 14.dp)) }
            }
            items(topic?.items.orEmpty(), key = { it.id }) { report ->
                Rule()
                Column(Modifier.fillMaxWidth().clickable { runCatching { links.openUri(report.url) } }.padding(vertical = 12.dp)) {
                    BasicText(
                        buildAnnotatedString {
                            append("${newsTime(report.at, turkish)}, ${report.outlet}")
                            if (report.new && report.changed) withStyle(SpanStyle(color = palette.accentBright, fontWeight = FontWeight.SemiBold)) { append("  ${t.isNew}") }
                        }, style = HbType.read.copy(fontSize = 13.5.sp, lineHeight = 1.4.em, color = palette.textFaint),
                    )
                    Words(report.note, 16.sp, FontWeight.SemiBold)
                    if (report.note != report.title) Meta(report.title)
                }
            }
        }
        Row(Modifier.padding(horizontal = 20.dp, vertical = 12.dp)) { Pill(t.unfollow, onClick = onDrop) }
    }
}

private enum class Page { Loading, More, End, Failed }

/** Every other headline of the last two days, and what has been muted. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RestPage(desk: NewsDesk, config: AppConfig, api: IgorApi, turkish: Boolean, onBack: () -> Unit, onUnmute: (Int) -> Unit) {
    val t = LocalStrings.current.news
    val links = LocalUriHandler.current
    val scope = rememberCoroutineScope()
    var topic by remember { mutableStateOf<String?>(null) }
    var rows by remember(topic) { mutableStateOf<List<NewsHeadline>>(emptyList()) }
    var state by remember(topic) { mutableStateOf(Page.Loading) }
    val onPage = remember(desk.edition) { desk.edition?.stories.orEmpty().flatMap { it.itemIds }.toSet() }
    suspend fun load() {
        state = Page.Loading
        val next = api.fetchNewsHeadlines(config, before = rows.lastOrNull()?.id, category = topic)
        if (next != null) rows = rows + next
        state = when { next == null -> Page.Failed; next.size < IgorApi.NEWS_PAGE -> Page.End; else -> Page.More }
    }
    LaunchedEffect(topic) { load() }
    LazyColumn(Modifier.fillMaxSize().padding(horizontal = 20.dp)) {
        item {
            Back(t.frontPage, onBack)
            Filter(t.topics, topic) { topic = it }
            if (desk.muted.isNotEmpty()) {
                Meta(t.mutedTopics, Modifier.padding(top = 6.dp, bottom = 8.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    desk.muted.forEach { topic ->
                        Box(Modifier.semantics { contentDescription = t.unmute(topic.name) }) { Pill("${topic.name} ×") { onUnmute(topic.id) } }
                    }
                }
                Spacer(Modifier.height(10.dp))
            }
        }
        items(rows.filter { it.id !in onPage }, key = { it.id }) { row ->
            Column(Modifier.fillMaxWidth().clickable { runCatching { links.openUri(row.url) } }.padding(vertical = 12.dp)) {
                Words(row.title, 16.sp, FontWeight.Medium, line = 1.3)
                Meta("${row.outlet}, ${newsTime(row.at, turkish)}", Modifier.padding(top = 3.dp))
            }
            Rule()
        }
        item {
            Box(Modifier.padding(vertical = 16.dp)) {
                when (state) {
                    Page.Loading -> Meta(t.loading)
                    Page.End -> Meta(t.noMore)
                    else -> Pill(if (state == Page.Failed) t.retry else t.more) { scope.launch { load() } }
                }
            }
        }
    }
}
