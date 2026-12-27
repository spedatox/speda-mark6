// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import org.junit.Assert.assertEquals
import org.junit.Test

/** The same cases as the desktop's reply-quote.test.cjs. */
class ReplyQuoteTest {
    @Test
    fun `a quoted story becomes parts, apart from the question`() {
        val sent = withQuotes(listOf("**Head**\nTake.\n[NTV](https://n.test/a), [Star](https://s.test)", "plain"), "Is it?\n\n> mine")
        val read = readQuotes(sent)
        assertEquals(
            listOf(
                listOf(
                    listOf(QuotePart("Head", bold = true)), listOf(QuotePart("Take.")),
                    listOf(QuotePart("NTV", url = "https://n.test/a"), QuotePart(", "), QuotePart("Star", url = "https://s.test")),
                ),
                listOf(listOf(QuotePart("plain"))),
            ), read.quotes,
        )
        assertEquals("Is it?\n\n> mine", read.text)
        assertEquals(sent, read.prefix + read.text)
    }

    @Test
    fun `ordinary messages and unsafe links stay as typed`() {
        assertEquals(QuotedMessage(emptyList(), "> **not** a quote", ""), readQuotes("> **not** a quote"))
        assertEquals("hi", withQuotes(emptyList(), "hi"))
        assertEquals(listOf(listOf(listOf(QuotePart("[x](javascript:alert)")))), readQuotes(withQuotes(listOf("[x](javascript:alert)"), "q")).quotes)
    }
}
