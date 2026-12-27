package com.speda.heartbreaker.domain

import com.speda.heartbreaker.data.MessageJson
import kotlinx.collections.immutable.toPersistentList
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

@Serializable
data class RoomInfo(
    val id: String,
    val title: String = "",
    val lead: String,
    val members: List<String>,
    val version: Int,
    val sequence: Long,
    @SerialName("active_run") val activeRun: String? = null,
)

@Serializable
data class RoomEvent(
    @SerialName("room_id") val roomId: String,
    val sequence: Long,
    @SerialName("run_id") val runId: String? = null,
    @SerialName("step_id") val stepId: String? = null,
    val speaker: String = "",
    val kind: String,
    val payload: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class RoomPage(val room: RoomInfo, val events: List<RoomEvent>, @SerialName("next_cursor") val nextCursor: Long)

fun canonicalRoomAgent(id: String) = if (id == "nightcrawler") "friday" else id
fun showTurnProgress(message: ChatMessage) = !message.status.isNullOrEmpty() &&
    (!message.isStreaming || message.content.isNotEmpty() || message.tools.isNotEmpty())
/** The live status line. A phone state this build knows is localized; anything else keeps the server's text. */
fun liveStatus(message: ChatMessage, phoneStates: Map<String, String>): String? =
    message.status?.ifEmpty { null }?.let { phoneStates[message.phone] ?: it }
fun JsonObject.roomText(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull

fun updateRoom(current: RoomInfo?, next: RoomInfo): RoomInfo =
    if (current?.id == next.id && (current.version > next.version ||
            current.version == next.version && current.sequence > next.sequence)) current else next

fun historyMessageCount(messages: List<ChatMessage>) = messages.count {
    it.roomNotice == null && !it.isWorkerAnchor && (!it.id.startsWith("coord:") || it.serverMessageId != null)
}

fun mergeRoomHistory(loaded: List<ChatMessage>, current: List<ChatMessage>): List<ChatMessage> = loaded.map { incoming ->
    val live = current.firstOrNull { it.id == incoming.id || !it.isWorkerAnchor && it.coordinationStepId != null && it.coordinationStepId == incoming.coordinationStepId }
    if (live != null && live.isStreaming && live.roomEventSequence > maxOf(incoming.roomEventSequence, incoming.roomSequence ?: 0)) live else incoming
}

private fun orderedRoomRows(messages: List<ChatMessage>): List<ChatMessage> {
    val ordered = messages.filter { it.roomOrder != null }.sortedBy { it.roomOrder }.iterator()
    return messages.map { if (it.roomOrder != null) ordered.next() else it }
}

/** Picks the durable events an open chat replays: membership, steps that waited on a command, and the
 *  end of those steps' runs. Run events name no step, so they are matched by run. */
class RoomFeed {
    private val steps = mutableSetOf<String>()
    private val runs = mutableSetOf<String>()
    fun replays(event: RoomEvent): Boolean {
        if (event.kind == "step_waiting" && event.payload.roomText("mode") != "consult" && event.stepId != null) {
            steps.add(event.stepId)
            event.runId?.let { runs.add(it) }
        }
        if (event.kind == "membership") return true
        if (event.stepId != null) return event.stepId in steps
        return event.runId in runs && event.kind in setOf("run_stopped", "resume_requested", "round_finished")
    }
}

/** A stopped run speaks no more: end its unfinished replies, except any that resumed after this stop. */
private fun settleRun(messages: List<ChatMessage>, event: RoomEvent): List<ChatMessage> {
    fun open(m: ChatMessage) = m.coordinationRunId == event.runId &&
        maxOf(m.roomEventSequence, m.roomSequence ?: 0) < event.sequence && (m.isStreaming || !m.status.isNullOrEmpty())
    if (messages.none(::open)) return messages
    return messages.map { if (open(it)) it.copy(isStreaming = false, thinkingDone = true, status = null, phone = null,
        roomEventSequence = event.sequence) else it }
}

/** Public room-v1 frames only. Per-step sequence fences keep replay from erasing newer history. */
fun foldRoomMessages(current: List<ChatMessage>, event: RoomEvent, placeholderId: String, sessionId: Int): List<ChatMessage> {
    val p = event.payload
    val messages = if (event.kind == "run_stopped" && event.runId != null) settleRun(current, event) else current
    if (event.kind == "run_stopped" && event.runId != null) {
        if (p.roomText("status") != "reconciling") return messages
        val id = "coord:hold:${event.runId}"
        if (messages.any { it.id == id && (it.roomSequence ?: 0) >= event.sequence ||
                it.coordinationRunId == event.runId && it.isError && it.errorNote == p.roomText("reason") }) return messages
        return orderedRoomRows(messages.filter { it.id != id && it.id != placeholderId } + ChatMessage(
            id, Role.Assistant, "", isError = true, errorNote = p.roomText("reason") ?: "The outcome is being verified.",
            roomSequence = event.sequence, roomOrder = event.sequence, roomEventSequence = event.sequence, sessionId = sessionId))
    }
    if (event.runId != null && (event.kind == "resume_requested" || event.kind == "round_finished"))
        return messages.filterNot { it.id == "coord:hold:${event.runId}" && (it.roomSequence ?: 0) < event.sequence }
    if (event.kind == "membership") {
        val id = "room:${event.roomId}:${event.sequence}"
        if (messages.any { it.id == id }) return messages
        return orderedRoomRows(messages + ChatMessage(id, Role.Assistant, "", roomNotice = p,
            roomSequence = event.sequence, roomOrder = event.sequence, sessionId = sessionId))
    }
    if (event.kind == "user_message") {
        val serverId = (p["message_id"] as? JsonPrimitive)?.intOrNull ?: return messages
        var index = messages.indexOfFirst { it.role == Role.User && (it.serverMessageId == serverId || it.id == "$serverId") }
        if (index < 0) index = messages.indexOfLast { it.role == Role.User && it.serverMessageId == null &&
            it.id.toIntOrNull() == null && it.content == p.roomText("text") }
        if ((p["replay"] as? JsonPrimitive)?.booleanOrNull == true && index >= 0) return messages
        val row = (messages.getOrNull(index) ?: ChatMessage("$serverId", Role.User, "")).copy(
            content = p.roomText("text").orEmpty(), serverMessageId = serverId, roomSequence = event.sequence,
            roomOrder = event.sequence, sessionId = sessionId)
        return orderedRoomRows(if (index < 0) messages + row else messages.mapIndexed { at, m -> if (at == index) row else m })
    }
    val step = event.stepId ?: return messages
    val index = messages.indexOfFirst { it.coordinationStepId == step && !it.isWorkerAnchor }
    val existing = messages.getOrNull(index)
    if (existing != null && event.sequence <= maxOf(existing.roomEventSequence, existing.roomSequence ?: 0))
        return if (event.kind == "speaker_started") messages.filter { it.id != placeholderId } else messages
    if (event.kind == "speaker_started") {
        if (p.roomText("mode") == "consult") return messages
        val row = (existing ?: ChatMessage("coord:$step", Role.Assistant, "")).copy(
            id = "coord:$step", speaker = event.speaker, coordinationStepId = step, coordinationRunId = event.runId, sessionId = sessionId,
            content = "", tools = kotlinx.collections.immutable.persistentListOf(), files = null, thinking = null,
            thinkingDone = false, thinkingRedacted = false, isStreaming = true, isError = false, errorNote = null,
            roomSequence = event.sequence, roomOrder = event.sequence, roomEventSequence = event.sequence)
        val rows = if (index < 0) messages + row else messages.mapIndexed { at, m -> if (at == index) row else m }
        return orderedRoomRows(rows.filter { it.id != placeholderId })
    }
    if (existing == null && event.kind == "step_waiting") return messages + ChatMessage(
        id = "coord:$step", role = Role.Assistant, content = p.roomText("text").orEmpty(),
        speaker = event.speaker, coordinationStepId = step, coordinationRunId = event.runId, sessionId = sessionId,
        isStreaming = false, status = p.roomText("status") ?: "Command running", phone = p.roomText("phone"), roomSequence = event.sequence, roomOrder = event.sequence,
        roomEventSequence = event.sequence)
    if (existing == null) return messages
    val data = p["data"] ?: JsonNull
    val next = when (event.kind) {
        "progress" -> existing.copy(status = p.roomText("text") ?: existing.status, phone = p.roomText("phone"))
        "step_waiting" -> existing.copy(isStreaming = false, status = p.roomText("status") ?: "Command running", phone = p.roomText("phone"))
        "operation_finished" -> existing.copy(status = "Command ${p.roomText("status") ?: "finished"}", phone = p.roomText("phone"))
        "step_resumed" -> existing.copy(isStreaming = true, status = null)
        "delta" -> existing.copy(content = existing.content + p.roomText("text").orEmpty(), status = null)
        "message" -> existing.copy(content = p.roomText("text").orEmpty(), isStreaming = false,
            serverMessageId = (p["message_id"] as? JsonPrimitive)?.intOrNull, roomSequence = event.sequence,
            status = null, thinkingDone = true)
        "thinking" -> existing.copy(thinking = existing.thinking.orEmpty() + (data as? JsonObject)?.roomText("text").orEmpty(),
            thinkingRedacted = existing.thinkingRedacted || ((data as? JsonObject)?.get("redacted") as? JsonPrimitive)?.booleanOrNull == true)
        "tool" -> existing.copy(thinkingDone = true, tools = MessageJson.toolFrom(data)?.let {
            (existing.tools + it.copy(afterChars = existing.content.length)).toPersistentList()
        } ?: existing.tools)
        "tool_result" -> existing.copy(tools = existing.tools.map { tool ->
            val result = data as? JsonObject
            if (tool.id == result?.roomText("id")) tool.copy(result = result.roomText("result")) else tool
        }.toPersistentList())
        "file" -> existing.copy(files = MessageJson.fileFrom(data)?.let {
            (existing.files.orEmpty() + it).toPersistentList()
        } ?: existing.files)
        "contribution_stopped", "contribution_skipped" -> existing.copy(isStreaming = false, isError = true,
            thinkingDone = true, errorNote = p.roomText("reason") ?: "Contribution stopped", status = null)
        else -> return messages
    }.copy(roomEventSequence = event.sequence, coordinationRunId = event.runId ?: existing.coordinationRunId)
    return messages.mapIndexed { at, m -> if (at == index) next else m }
}
