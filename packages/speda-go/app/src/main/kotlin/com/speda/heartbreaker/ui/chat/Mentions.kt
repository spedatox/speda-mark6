// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.InlineTextContent
import androidx.compose.foundation.text.appendInlineContent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.Placeholder
import androidx.compose.ui.text.PlaceholderVerticalAlign
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.brand.AgentMark
import com.speda.heartbreaker.designsystem.brand.Finish
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.findAgentMentions
import com.speda.heartbreaker.domain.mentionAgentName
import com.speda.heartbreaker.ui.HbText

/**
 * A message's text with its @mentions drawn as chips — the agent's mark and its
 * name in bold, in its own colour. The desktop's `AgentMentionText`. The text
 * underneath is unchanged: copying a bubble still yields `@Optimus`.
 */
@Composable
fun MentionText(text: String, style: TextStyle, color: Color, modifier: Modifier = Modifier) {
    val mentions = remember(text) { findAgentMentions(text) }
    if (mentions.isEmpty()) {
        HbText(text, modifier = modifier, style = style, color = color)
        return
    }
    val annotated = remember(text, mentions) {
        buildAnnotatedString {
            var cursor = 0
            mentions.forEach { m ->
                append(text.substring(cursor, m.start))
                appendInlineContent(markKey(m.agentId), alternateText = "@")
                withStyle(SpanStyle(fontWeight = FontWeight.Bold, color = roomColor(m.agentId))) {
                    append(m.text.substring(1))
                }
                cursor = m.end
            }
            append(text.substring(cursor))
        }
    }
    val marks = remember(mentions) {
        mentions.map { it.agentId }.distinct().associate { id ->
            markKey(id) to InlineTextContent(
                Placeholder(1.25.em, 1.em, PlaceholderVerticalAlign.TextCenter),
            ) { AgentMark(id, roomColor(id), 16.dp, finish = Finish.Flat) }
        }
    }
    BasicText(
        annotated,
        modifier = modifier,
        style = style.merge(TextStyle(color = color)),
        inlineContent = marks,
    )
}

private fun markKey(agentId: String) = "mention-mark-$agentId"

/**
 * The composer's half: mentions in the draft are drawn in their agent's colour
 * and bold as they are typed. A text field cannot hold the mark itself, so the
 * colour and weight carry the chip; the text and caret are untouched
 * ([OffsetMapping.Identity]), which keeps IME composition, selection and undo
 * exactly as Android does them.
 */
class MentionHighlight(private val fill: Color) : VisualTransformation {
    override fun filter(text: AnnotatedString): TransformedText {
        val mentions = findAgentMentions(text.text)
        if (mentions.isEmpty()) return TransformedText(text, OffsetMapping.Identity)
        val styled = buildAnnotatedString {
            append(text)
            mentions.forEach { m ->
                addStyle(
                    SpanStyle(fontWeight = FontWeight.Bold, color = roomColor(m.agentId), background = fill),
                    m.start,
                    m.end,
                )
            }
        }
        return TransformedText(styled, OffsetMapping.Identity)
    }

    override fun equals(other: Any?): Boolean = other is MentionHighlight && other.fill == fill
    override fun hashCode(): Int = fill.hashCode()
}

/**
 * The roster, offered while the caret sits in an `@word` — the phone form of the
 * desktop's mention popup. A row of marks above the field rather than a list
 * over it, so the keyboard and the draft stay where they are.
 */
@Composable
fun MentionPicker(choices: List<String>, onPick: (String) -> Unit, modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    Row(
        modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .padding(bottom = 6.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        choices.forEach { id ->
            val color = roomColor(id)
            Row(
                Modifier
                    .clip(RoundedCornerShape(50))
                    .background(palette.glassFill)
                    .border(1.dp, color.copy(alpha = 0.45f), RoundedCornerShape(50))
                    .clickable(role = Role.Button) { onPick(id) }
                    .padding(start = 6.dp, end = 12.dp, top = 5.dp, bottom = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                AgentMark(id, color, 20.dp, finish = Finish.Flat)
                BasicText(
                    AnnotatedString(mentionAgentName(id)),
                    style = HbType.read.copy(fontSize = 13.sp, fontWeight = FontWeight.Bold, color = palette.text),
                )
            }
        }
    }
}
