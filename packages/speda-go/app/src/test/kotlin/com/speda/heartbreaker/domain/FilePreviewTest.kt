// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import org.junit.Assert.assertEquals
import org.junit.Test

/** The preview sheet opens the same files the desktop's side pane does. */
class FilePreviewTest {

    @Test
    fun `pdfs are recognised by extension or by the backend's kind`() {
        assertEquals(PreviewKind.PDF, previewKindOf("report.PDF"))
        assertEquals(PreviewKind.PDF, previewKindOf("report", kind = "pdf"))
    }

    @Test
    fun `images, svg and text follow the desktop tables`() {
        listOf("a.png", "a.jpg", "a.jpeg", "a.gif", "a.webp", "a.avif", "a.bmp", "a.ico").forEach {
            assertEquals(it, PreviewKind.IMAGE, previewKindOf(it))
        }
        assertEquals(PreviewKind.SVG, previewKindOf("diagram.svg"))
        listOf("a.txt", "a.md", "a.csv", "a.json", "a.yaml", "a.html", "a.py", "a.sql").forEach {
            assertEquals(it, PreviewKind.TEXT, previewKindOf(it))
        }
    }

    @Test
    fun `everything else is offered as a download`() {
        listOf("deck.pptx", "sheet.xlsx", "doc.docx", "archive.zip", "noextension").forEach {
            assertEquals(it, PreviewKind.UNSUPPORTED, previewKindOf(it))
        }
    }

    @Test
    fun `text previews are highlighted as their language`() {
        assertEquals("python", previewLanguageOf("x.py"))
        assertEquals("markdown", previewLanguageOf("x.md"))
        assertEquals("json", previewLanguageOf("x.json"))
        assertEquals("text", previewLanguageOf("x.log"))
    }
}
