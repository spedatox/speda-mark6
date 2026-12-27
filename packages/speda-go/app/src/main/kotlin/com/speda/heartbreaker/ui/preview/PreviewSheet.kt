// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.preview

import com.speda.heartbreaker.designsystem.theme.tracked
import com.speda.heartbreaker.designsystem.theme.hbCorner
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color as AndroidColor
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.data.Downloader
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.FileMeta
import com.speda.heartbreaker.domain.MAX_PREVIEW_BYTES
import com.speda.heartbreaker.domain.MAX_PREVIEW_TEXT
import com.speda.heartbreaker.domain.PreviewKind
import com.speda.heartbreaker.domain.previewKindOf
import com.speda.heartbreaker.domain.previewLanguageOf
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.chat.fmtBytes
import com.speda.heartbreaker.ui.prose.CodeBlockView
import com.speda.heartbreaker.ui.prose.SvgBlock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

/** What the sheet has to show, once the file has been looked at. */
private sealed interface Loaded {
    data object Loading : Loaded
    data object Unsupported : Loaded
    data object TooLarge : Loaded
    data object Failed : Loaded
    class Pdf(val bytes: ByteArray) : Loaded
    class Picture(val bitmap: ImageBitmap) : Loaded
    class Svg(val source: String) : Loaded
    class Text(val text: String, val truncated: Boolean) : Loaded
}

/**
 * A file the agent made, opened where it was produced — the phone's form of the
 * desktop's side-pane file tab (`FilePreview.tsx`). A PDF reads page by page, an
 * image pinches to zoom, text and code show in the same code block chat uses.
 * Anything else, or anything past the 64 MB limit, says so and offers the
 * download instead. The bytes are held in memory for the preview and never
 * saved; DOWNLOAD is what files it.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FilePreviewSheet(
    file: FileMeta,
    config: AppConfig,
    downloader: Downloader,
    downloadLabel: String,
    onDownload: () -> Unit,
    onDismiss: () -> Unit,
) {
    val t = LocalStrings.current.fileCard
    var loaded by remember(file.url) { mutableStateOf<Loaded>(Loaded.Loading) }
    LaunchedEffect(file.url) {
        val kind = previewKindOf(file.name, file.kind)
        loaded = when {
            kind == PreviewKind.UNSUPPORTED -> Loaded.Unsupported
            file.size > MAX_PREVIEW_BYTES -> Loaded.TooLarge
            else -> {
                val bytes = downloader.fetch(config, file.url, MAX_PREVIEW_BYTES)
                if (bytes == null) Loaded.Failed else withContext(Dispatchers.Default) { decode(kind, bytes) }
            }
        }
    }

    PreviewSheetFrame(
        title = file.title.ifBlank { file.name },
        subtitle = "${file.kind} · ${fmtBytes(file.size)}",
        action = downloadLabel to onDownload,
        onDismiss = onDismiss,
    ) {
        when (val l = loaded) {
            Loaded.Loading -> Notice(t.loading)
            Loaded.Unsupported -> Notice(t.unsupported)
            Loaded.TooLarge -> Notice(t.tooLarge)
            Loaded.Failed -> Notice(t.previewFailed)
            is Loaded.Pdf -> PdfPages(l.bytes)
            is Loaded.Picture -> ZoomBox { Image(l.bitmap, contentDescription = file.name, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize()) }
            is Loaded.Svg -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp)) { SvgBlock(l.source) }
            is Loaded.Text -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp)) {
                if (l.truncated) Notice(t.textTruncated, Modifier.padding(bottom = 8.dp))
                CodeBlockView(language = previewLanguageOf(file.name), code = l.text)
            }
        }
    }
}

/** An image already on screen (an attachment in the transcript), opened full
 *  size with pinch-to-zoom. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ImagePreviewSheet(bitmap: ImageBitmap, title: String, onDismiss: () -> Unit) {
    PreviewSheetFrame(title = title, subtitle = "${bitmap.width} × ${bitmap.height}", action = null, onDismiss = onDismiss) {
        ZoomBox { Image(bitmap, contentDescription = title, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize()) }
    }
}

private fun decode(kind: PreviewKind, bytes: ByteArray): Loaded = when (kind) {
    PreviewKind.PDF -> Loaded.Pdf(bytes)
    PreviewKind.IMAGE -> BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
        ?.let { Loaded.Picture(it.asImageBitmap()) } ?: Loaded.Failed
    PreviewKind.SVG -> Loaded.Svg(bytes.decodeToString())
    PreviewKind.TEXT -> Loaded.Text(
        text = bytes.copyOf(minOf(bytes.size, MAX_PREVIEW_TEXT)).decodeToString(),
        truncated = bytes.size > MAX_PREVIEW_TEXT,
    )
    PreviewKind.UNSUPPORTED -> Loaded.Unsupported
}

/** The sheet itself: a header with the title, the readout and the actions,
 *  over a body that fills the rest. Opened fully, never half-way. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PreviewSheetFrame(
    title: String,
    subtitle: String,
    action: Pair<String, () -> Unit>?,
    onDismiss: () -> Unit,
    body: @Composable () -> Unit,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.fileCard
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = palette.base,
        scrimColor = Tone.black.copy(alpha = 0.6f),
    ) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(0.92f)) {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 12.dp, bottom = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Column(Modifier.weight(1f)) {
                    BasicText(
                        AnnotatedString(title),
                        style = HbType.read.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = palette.text),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    BasicText(
                        AnnotatedString(subtitle),
                        style = HbType.readout.copy(fontSize = 10.sp, letterSpacing = 0.06.tracked, color = palette.textFaint),
                    )
                }
                action?.let { (label, run) -> SheetButton(label, label, run) }
                SheetButton("✕", t.close, onDismiss)
            }
            Box(
                Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .background(palette.void)
                    .clipToBounds(),
                contentAlignment = Alignment.Center,
            ) { body() }
        }
    }
}

@Composable
private fun SheetButton(text: String, label: String, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Box(
        Modifier
            .clip(hbCorner(8.dp))
            .background(palette.glassFill)
            .clickable(onClickLabel = label, role = Role.Button, onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 6.dp),
    ) {
        BasicText(
            AnnotatedString(text),
            style = HbType.headerBar.copy(fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.1.tracked, color = palette.text),
        )
    }
}

@Composable
private fun Notice(text: String, modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    BasicText(
        AnnotatedString(text),
        modifier = modifier.padding(24.dp),
        style = HbType.read.copy(fontSize = 13.sp, color = palette.textDim),
    )
}

/**
 * Pinch to zoom (1–5×), drag to pan while zoomed, double-tap to reset. A single
 * finger at 1× is left alone, so the sheet still drags down to close and a PDF
 * still scrolls.
 */
@Composable
private fun ZoomBox(content: @Composable () -> Unit) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    Box(
        Modifier
            .fillMaxSize()
            .pointerInput(Unit) {
                detectTapGestures(onDoubleTap = { scale = 1f; offset = Offset.Zero })
            }
            .pointerInput(Unit) {
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false)
                    do {
                        val event = awaitPointerEvent()
                        if (event.changes.size > 1 || scale > 1f) {
                            scale = (scale * event.calculateZoom()).coerceIn(1f, 5f)
                            offset = if (scale <= 1f) Offset.Zero else offset + event.calculatePan()
                            event.changes.forEach { if (it.positionChanged()) it.consume() }
                        }
                    } while (event.changes.any { it.pressed })
                }
            }
            .graphicsLayer {
                scaleX = scale
                scaleY = scale
                translationX = offset.x
                translationY = offset.y
            },
    ) { content() }
}

/**
 * A PDF, page by page, through the platform's own [PdfRenderer] — no library.
 * Pages render on demand as they scroll into view, one at a time (the renderer
 * allows a single open page), at the width they are shown at.
 */
@Composable
private fun PdfPages(bytes: ByteArray) {
    val context = LocalContext.current
    val t = LocalStrings.current.fileCard
    // PdfRenderer needs a seekable file descriptor, not a byte array.
    val opened = remember(bytes) {
        runCatching {
            val file = File.createTempFile("preview", ".pdf", context.cacheDir)
            file.writeBytes(bytes)
            val fd = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
            Triple(file, fd, PdfRenderer(fd))
        }.getOrNull()
    }
    DisposableEffect(opened) {
        onDispose {
            opened?.let { (file, fd, renderer) ->
                runCatching { renderer.close() }
                runCatching { fd.close() }
                file.delete()
            }
        }
    }
    if (opened == null) { Notice(t.pdfFailed); return }
    val renderer = opened.third
    val lock = remember(renderer) { Mutex() }
    ZoomBox {
        BoxWithConstraints(Modifier.fillMaxSize()) {
            val widthPx = with(LocalDensity.current) { (maxWidth - 24.dp).roundToPx() }.coerceAtLeast(1)
            LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(renderer.pageCount) { index -> PdfPage(renderer, index, widthPx, lock) }
            }
        }
    }
}

@Composable
private fun PdfPage(renderer: PdfRenderer, index: Int, widthPx: Int, lock: Mutex) {
    var page by remember(index, widthPx) { mutableStateOf<ImageBitmap?>(null) }
    var ratio by remember(index) { mutableFloatStateOf(1.414f) }
    LaunchedEffect(index, widthPx) {
        page = lock.withLock {
            withContext(Dispatchers.IO) {
                runCatching {
                    val p = renderer.openPage(index)
                    try {
                        ratio = p.height.toFloat() / p.width.coerceAtLeast(1)
                        val bitmap = Bitmap.createBitmap(widthPx, (widthPx * ratio).toInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888)
                        bitmap.eraseColor(AndroidColor.WHITE)
                        p.render(bitmap, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                        bitmap.asImageBitmap()
                    } finally {
                        p.close()
                    }
                }.getOrNull()
            }
        }
    }
    val bitmap = page
    if (bitmap != null) {
        Image(bitmap, contentDescription = null, modifier = Modifier.fillMaxWidth().aspectRatio(1f / ratio))
    } else {
        Box(Modifier.fillMaxWidth().aspectRatio(1f / ratio).background(Tone.white.copy(alpha = 0.06f)))
    }
}
