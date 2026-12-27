package com.speda.heartbreaker.domain

import com.speda.heartbreaker.data.IgorApi
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZonedDateTime

class NewsDeskTest {
    private val now = ZonedDateTime.parse("2026-12-27T15:00:00+03:00[Europe/Istanbul]")
    private val config = AppConfig("https://fixture.invalid", "test-key", "nightcrawler")
    private val calls = mutableListOf<String>()

    private fun api(code: Int = 200, body: String = "{}") = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
        calls += "${request.method} ${request.url.encodedPath}${request.url.encodedQuery?.let { "?$it" }.orEmpty()} $sent".trim()
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("x")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build().let { IgorApi(it, it) }

    @Test
    fun timesReadTheWayAPersonSaysThem() {
        assertEquals("bugün 07.00", newsTime("2026-12-27T04:00:00+00:00", true, now))
        assertEquals("dün 17.30", newsTime("2026-12-26T14:30:00+00:00", true, now))
        assertEquals("cuma 11.11", newsTime("2026-12-25T08:11:00+00:00", true, now))
        assertEquals("Friday 11:11", newsTime("2026-12-25T08:11:00+00:00", false, now))
        assertEquals("1 December 12:00", newsTime("2026-12-01T09:00:00+00:00", false, now))
        // 23:30 UTC is already the next day in Istanbul.
        assertEquals("today 02:30", newsTime("2026-12-26T23:30:00+00:00", false, now))
    }

    @Test
    fun readsTheDeskAndCarriesTheStoryIntoAQuestion() = runBlocking {
        val desk = api(body = """{"today":"2026-12-27","edition":{"id":4,"day":"2026-12-27","language":"tr","created_at":"x",
            "headline_count":1590,"stories":[
             {"id":0,"take":"Take.","sub":"Why.","headline":"Head","subject":"S","section":"AI","say":"Say.","at":"2026-12-27T04:00:00+00:00",
              "sources":[{"outlet":"NTV","url":"https://n.test"},{"outlet":"Star","url":null}],"item_ids":[7],"topic_id":null},
             {"id":1,"take":"Hidden.","headline":"H","subject":"M","say":"x","at":"2026-12-27T04:00:00+00:00","topic_id":3,"muted":true}]},
            "topics":[{"id":2,"name":"Van depremi","new":2}],"muted":[{"id":3,"name":"M"}]}""").fetchNewsDesk(config)!!
        val edition = desk.edition!!
        assertEquals(2, desk.topics.single().new)
        assertEquals("Take. Why.", newsScript(edition))
        assertEquals("$REPLY_CONTEXT\n> **Head**\n> Take.\n> [NTV](https://n.test)\n\nDoğru mu?", newsQuestion(" Doğru mu? ", edition.stories[0]))
    }

    @Test
    fun followingMutingAndPagingAskForExactlyThat() = runBlocking {
        val api = api()
        assertTrue(api.markNewsStory(config, 4, 1, muted = true))
        assertTrue(api.dropNewsTopic(config, 9))
        assertTrue(api.markNewsTopicSeen(config, 9))
        api(body = "[]").fetchNewsHeadlines(config, before = 120)
        assertEquals(
            listOf("""POST /news/topics {"edition_id":4,"story_id":1,"muted":true}""", "DELETE /news/topics/9",
                "POST /news/topics/9/seen", "GET /news/items?since_hours=48&limit=60&before_id=120"), calls,
        )
    }

    @Test
    fun aRefusalIsReportedAsOne() = runBlocking {
        assertNull(api(code = 500).fetchNewsDesk(config))
        assertFalse(api(code = 503).writeNewsEdition(config))
    }

    @Test
    fun `the page offers its own topics once each, in page order`() {
        val story = NewsStory(0, take = "T", headline = "H", subject = "S", say = "x", at = "")
        val page = listOf("Kripto", "", "Dünya", "Kripto").map { story.copy(section = it) }
        assertEquals(listOf("Kripto", "Dünya"), newsSections(page))
    }
}
