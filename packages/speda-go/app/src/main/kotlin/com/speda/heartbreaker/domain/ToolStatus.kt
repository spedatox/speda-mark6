// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import com.speda.heartbreaker.i18n.AppStrings
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * Tool → natural-language status and one-line summaries. Literal port of the
 * TOOL_STATUS map, statusLabel and shortPath in Message.tsx. Plain Kotlin, not
 * @Composable, so the label text itself lives in the i18n dict
 * (`AppStrings.toolStatus`) and is handed in by the caller.
 */
object ToolStatus {

    private val MCP_HASH_SUFFIX = Regex("_[0-9a-fA-F]{10}$")
    private val WORD_SEP = Regex("[_\\-\\s.]+")
    private val CAMEL = Regex("([a-z0-9])([A-Z])")

    private val VERBS = setOf(
        "add", "archive", "cancel", "check", "clear", "click", "close", "copy", "create",
        "delete", "download", "draft", "edit", "execute", "fetch", "fill", "find", "forward",
        "generate", "get", "hover", "insert", "label", "list", "lookup", "mark", "move",
        "navigate", "open", "patch", "post", "press", "query", "read", "remove", "rename",
        "reply", "resolve", "respond", "run", "scan", "schedule", "search", "select", "send",
        "set", "share", "start", "stop", "submit", "summarize", "take", "trash", "type",
        "update", "upload", "watch", "write",
    )
    private val COLLECTION_VERBS = setOf("list", "search", "find", "query", "clear", "scan")
    private val PREPOSITIONS = setOf("to", "from", "for", "in", "on", "by", "with", "into", "of")

    private fun words(raw: String): List<String> {
        val out = ArrayList<String>()
        for (w in raw.trim().replace(CAMEL, "$1_$2").split(WORD_SEP)) {
            if (w.isEmpty()) continue
            val lw = w.lowercase()
            if (out.isEmpty() || out.last() != lw) out.add(lw)
        }
        return out
    }

    private fun singular(w: String): String =
        if (w.length > 3 && w.endsWith("s") && !w.endsWith("ss")) w.dropLast(1) else w

    /**
     * `tasks_list_lists` -> `List task lists`. Literal port of
     * `humanize_tool_name` (app/core/tool_labels.py) and `humanizeToolName`
     * (Heartbreaker lib/toolName.ts) — keep the three in step.
     */
    fun humanizeToolName(raw: String): String {
        val ws = words(raw)
        if (ws.isEmpty()) return raw.trim()
        var p: List<String> = ws
        if (ws.size >= 2 && ws[0] !in VERBS && ws[1] in VERBS) {
            val domain = ws[0]; val verb = ws[1]; val rest = ws.drop(2)
            p = when {
                rest.isEmpty() -> listOf(verb, if (verb in COLLECTION_VERBS) domain else singular(domain))
                rest[0] in PREPOSITIONS -> listOf(verb) + rest
                rest.size == 1 && rest[0].endsWith("ed") -> listOf(verb, rest[0], domain)
                else -> listOf(verb, singular(domain)) + rest
            }
        }
        return p.joinToString(" ").replaceFirstChar { it.uppercase() }
    }

    /**
     * Best-effort label from the wire identity alone, for tools stored before
     * the backend sent `display_name`. Port of `formatToolName` in
     * Heartbreaker: strips `mcp_<server>_<slug>_<hash>` / `mcp__<server>__<tool>`.
     */
    fun formatToolName(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return ""
        if (trimmed.startsWith("mcp__")) {
            val tool = trimmed.drop(5).split("__").drop(1).joinToString("_")
            return humanizeToolName(tool.ifEmpty { trimmed.drop(5) })
        }
        if (!trimmed.startsWith("mcp_")) return humanizeToolName(trimmed)
        val parts = trimmed.drop(4).replace(MCP_HASH_SUFFIX, "").split('_').filter { it.isNotEmpty() }
        val lower = parts.map { it.lowercase() }
        var start = (1 until lower.size).firstOrNull { lower[it] == lower[it - 1] } ?: -1
        if (start < 0) start = (1 until lower.size).firstOrNull { lower[it] == lower[0] } ?: -1
        return humanizeToolName((if (start > 0) parts.drop(start) else parts).joinToString("_"))
    }

    /** The label a person sees for a tool call: the backend's, else derived. */
    fun displayName(tool: ToolBadge): String =
        tool.displayName?.trim()?.takeIf { it.isNotEmpty() } ?: formatToolName(tool.name)

    fun displayName(raw: String): String = formatToolName(raw)

    fun statusLabel(tool: ToolBadge, t: AppStrings): String =
        t.toolStatus.labels[tool.name] ?: t.toolStatus.usingTool(displayName(tool))

    fun statusLabel(toolName: String, t: AppStrings): String =
        t.toolStatus.labels[toolName] ?: t.toolStatus.usingTool(formatToolName(toolName))

    /** Keep the last two path segments so long paths stay readable. */
    fun shortPath(p: String): String {
        val parts = p.split('/', '\\').filter { it.isNotEmpty() }
        return if (parts.size <= 2) p else "…/" + parts.takeLast(2).joinToString("/")
    }
}

/** Read a string field from a tool's JSON input, or null. */
fun ToolBadge.str(key: String): String? {
    val obj = input as? JsonObject ?: return null
    val prim = obj[key] as? JsonPrimitive ?: return null
    return if (prim.isString) prim.content else null
}

/** All string fields of the tool input, in order (for the generic detail view). */
fun ToolBadge.inputRows(): List<Pair<String, String>> {
    val obj = (input as? JsonObject) ?: return emptyList()
    val rows = ArrayList<Pair<String, String>>()
    for ((k, v) in obj) {
        val prim = v as? JsonPrimitive
        val value = if (prim != null && prim.isString) prim.content else v.toString()
        if (value.isEmpty() || value == "null") continue
        rows.add(k to if (value.length > 400) value.take(400) + "…" else value)
    }
    return rows
}

/** String rendering of a raw tool input value — content for a string primitive, else its JSON form. */
private fun jsonValueString(v: JsonElement): String {
    val prim = v as? JsonPrimitive
    return if (prim != null && prim.isString) prim.content else v.toString()
}

// The arg a human would recognise the call by, in preference order.
private val PREFERRED_ARG_KEYS = listOf(
    "path", "file_path", "command", "query", "question", "url",
    "name", "action", "agent_id", "prompt",
)

/**
 * The single most identifying argument, rendered as `(key: value)`. Literal
 * port of primaryArg in Message.tsx — used by the ToolFeed row's compact
 * one-line summary alongside the tool's raw name.
 */
fun ToolBadge.primaryArg(): String? {
    val obj = input as? JsonObject ?: return null
    val keys = obj.keys.toList()
    if (keys.isEmpty()) return null
    val key = PREFERRED_ARG_KEYS.firstOrNull { k ->
        val v = obj[k]
        v != null && v !is JsonNull && jsonValueString(v).isNotEmpty()
    } ?: keys.first()
    val raw = obj[key] ?: return null
    var value = jsonValueString(raw)
    if (key == "path" || key == "file_path") value = ToolStatus.shortPath(value)
    if (value.length > 44) value = value.take(44) + "…"
    return "($key: $value)"
}

/** A short "what came back", taken from the real result text. Port of resultSummary. */
fun ToolBadge.resultSummary(): String? {
    val r = result ?: return null
    val first = r.lineSequence().firstOrNull { it.isNotBlank() }?.trim() ?: return null
    if (first.isEmpty()) return null
    return if (first.length > 38) first.take(38) + "…" else first
}

enum class ToolStepState { Running, Unconfirmed, Failed, Done }

/** Port of stepState. A tool without a receipt has no confirmed outcome. */
fun ToolBadge.stepState(live: Boolean): ToolStepState {
    val r = result?.trimStart()?.lowercase()
        ?: return if (live) ToolStepState.Running else ToolStepState.Unconfirmed
    if (Regex("^(error|traceback|exception)\\b").containsMatchIn(r) || r.contains("error:")) {
        return ToolStepState.Failed
    }
    return ToolStepState.Done
}
