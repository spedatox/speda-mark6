// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

/**
 * What a file opens as in the preview sheet — the tables from heartbreaker
 * `components/FilePreview.tsx`, so a file the desktop previews is a file the
 * phone previews, and the same file falls back to "download it" on both.
 */
enum class PreviewKind { PDF, IMAGE, SVG, TEXT, UNSUPPORTED }

/** Files past this are not fetched for preview at all — desktop MAX_PREVIEW. */
const val MAX_PREVIEW_BYTES = 64L * 1024 * 1024

/** Text past this is cut, with a note — desktop MAX_TEXT. */
const val MAX_PREVIEW_TEXT = 256 * 1024

private val IMAGE_EXTENSIONS = setOf("png", "jpg", "jpeg", "gif", "webp", "avif", "bmp", "ico")
private val TEXT_EXTENSIONS = setOf("txt", "md", "csv", "tsv", "json", "log", "yaml", "yml", "xml", "html", "css", "js", "ts", "py", "sql")

/**
 * [name] is the file name; [kind] is the backend's own label for it, which wins
 * for PDFs exactly as on the desktop. SVG is split out from the other images
 * because Android has no bitmap decoder for it: it is drawn by the same SVG
 * renderer chat uses for diagrams.
 */
fun previewKindOf(name: String, kind: String = ""): PreviewKind {
    val ext = name.substringAfterLast('.', "").lowercase()
    return when {
        ext == "pdf" || kind.equals("pdf", ignoreCase = true) -> PreviewKind.PDF
        ext == "svg" -> PreviewKind.SVG
        ext in IMAGE_EXTENSIONS -> PreviewKind.IMAGE
        ext in TEXT_EXTENSIONS -> PreviewKind.TEXT
        else -> PreviewKind.UNSUPPORTED
    }
}

/** The code-block language a text preview is highlighted as. */
fun previewLanguageOf(name: String): String = when (val ext = name.substringAfterLast('.', "").lowercase()) {
    "md" -> "markdown"
    "py" -> "python"
    "js" -> "javascript"
    "ts" -> "typescript"
    "yml" -> "yaml"
    "txt", "log", "csv", "tsv" -> "text"
    else -> ext
}
