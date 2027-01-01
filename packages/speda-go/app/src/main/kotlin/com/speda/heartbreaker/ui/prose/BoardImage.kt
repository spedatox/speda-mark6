// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.prose

import com.speda.heartbreaker.designsystem.theme.hbCorner
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.min
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.SourceImage
import com.speda.heartbreaker.domain.isImageUrl
import com.speda.heartbreaker.domain.siteName
import com.speda.heartbreaker.i18n.LocalStrings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Resolves a third-party image URL into bytes, by asking Igor to fetch it.
 * Provided at the app root; defaults to "cannot resolve", so a preview renders
 * the window without its picture instead of crashing — the same contract the
 * route and place resolvers use.
 *
 * The picture is NOT loaded from its origin, and that is the point rather than
 * an inconvenience. A client that fetched `https://target.example/photo.jpg`
 * directly would tell that server the owner's IP and the moment he looked; on a
 * board about a person, that is precisely what the board must not do. The fetch
 * happens on the server (igor `routers/media.py`), which is already making
 * requests of its own.
 */
val LocalBoardImageResolver = compositionLocalOf<suspend (String) -> ByteArray?> { { null } }

data class BoardImageState(val bitmap: ImageBitmap? = null, val finished: Boolean = false)

@Composable
fun rememberBoardImage(url: String): BoardImageState {
    val resolve = LocalBoardImageResolver.current
    var image by remember(url, resolve) { mutableStateOf(BoardImageState()) }
    LaunchedEffect(url, resolve) {
        val bytes = if (isImageUrl(url)) resolve(url) else null
        val bitmap = bytes?.let {
            withContext(Dispatchers.Default) {
                decodeForScreen(bytes)?.asImageBitmap()
            }
        }
        image = BoardImageState(bitmap, finished = true)
    }
    return image
}

/** A press photo can be 16 megapixels, 64 MB once decoded; a few in one reply would exhaust a phone. */
private fun decodeForScreen(bytes: ByteArray): Bitmap? {
    val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
    var sample = 1
    while (maxOf(options.outWidth, options.outHeight) / (sample * 2) >= 1600) sample *= 2
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
}

private val MAX_PICTURE_HEIGHT = 360.dp

@Composable
fun ResearchImage(image: SourceImage, showCaption: Boolean = false) {
    val palette = LocalHbPalette.current
    val strings = LocalStrings.current.proseKind
    val state = rememberBoardImage(image.url)
    val bitmap = state.bitmap
    val captionStyle = HbType.read.copy(fontSize = 12.sp, color = palette.textDim)
    val shape = hbCorner(6.dp)

    Column(Modifier.padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
        if (bitmap != null) {
            // The picture's own shape: never enlarged, and no bars beside a tall one.
            // White shows only through a transparent one: most logos are dark ink for a white page.
            val ratio = bitmap.width.toFloat() / bitmap.height
            Image(
                bitmap = bitmap,
                contentDescription = image.caption.ifBlank { strings.image },
                contentScale = ContentScale.Fit,
                modifier = Modifier.widthIn(max = min(bitmap.width.dp, MAX_PICTURE_HEIGHT * ratio))
                    .aspectRatio(ratio)
                    .clip(shape).background(Tone.white).border(1.dp, palette.line, shape),
            )
        } else if (!state.finished) {
            Box(
                Modifier.fillMaxWidth().height(160.dp).border(1.dp, palette.line, shape),
                contentAlignment = Alignment.Center,
            ) { BasicText(strings.imageLoading, style = captionStyle) }
        } else {
            val label = strings.imageUnavailable
            val description = if (!showCaption && image.caption.isNotBlank()) {
                "$label · ${image.caption}"
            } else label
            BasicText(description, style = captionStyle)
        }
        if (showCaption && image.caption.isNotBlank()) BasicText(image.caption, style = captionStyle)
        image.source?.let { source ->
            val style = SpanStyle(color = palette.accentBright, textDecoration = TextDecoration.Underline)
            BasicText(buildAnnotatedString {
                withLink(LinkAnnotation.Url(source, TextLinkStyles(style = style))) { append("${siteName(source) ?: strings.openImageSource} ↗") }
            }, style = captionStyle)
        }
    }
}
