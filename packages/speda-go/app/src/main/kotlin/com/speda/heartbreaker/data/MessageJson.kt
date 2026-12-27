// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.data

import com.speda.heartbreaker.domain.SubagentRun
import com.speda.heartbreaker.domain.SubagentStep
import com.speda.heartbreaker.domain.ChatMessage
import com.speda.heartbreaker.domain.FileMeta
import com.speda.heartbreaker.domain.Role
import com.speda.heartbreaker.domain.ToolBadge
import com.speda.heartbreaker.domain.UploadedFile
import kotlinx.collections.immutable.toPersistentList
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.util.UUID

/**
 * Lenient, hand-rolled mapping between JSON and [ChatMessage]. Used for BOTH the
 * server (`/sessions/{id}/messages`, whose exact field types vary — e.g. `id` may
 * arrive as a number) and the offline transcript cache (whose format we own).
 * Hand-rolled rather than @Serializable because tool `input` is arbitrary JSON
 * and the message lists are PersistentList.
 */
object MessageJson {

    fun parseArray(array: JsonArray): List<ChatMessage> =
        array.mapNotNull { (it as? JsonObject)?.let(::parseMessage) }

    fun parseMessage(o: JsonObject): ChatMessage {
        val role = when (o["role"].asStringOrNull()) {
            "user" -> Role.User
            else -> Role.Assistant
        }
        val tools = (o["tools"] as? JsonArray).orEmpty()
            .mapNotNull { (it as? JsonObject)?.let(::parseTool) }
            .toPersistentList()
        val files = (o["files"] as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let(::parseFile) }
            ?.toPersistentList()
        val images = (o["images"] as? JsonArray)?.mapNotNull { it.asStringOrNull() }?.toPersistentList()
        val uploads = (o["uploads"] as? JsonArray)?.mapNotNull { u ->
            (u as? JsonObject)?.let { UploadedFile(it["name"].asStringOrNull().orEmpty(), it["size"].asLong()) }
        }?.toPersistentList()

        return ChatMessage(
            id = o["id"].asStringOrNull() ?: randomId(),
            role = role,
            content = o["content"].asStringOrNull().orEmpty(),
            tools = tools,
            isStreaming = false,
            isError = (o["isError"] as? JsonPrimitive)?.let { it.content == "true" } ?: false,
            errorNote = o["errorNote"].asStringOrNull(),
            images = images,
            files = files,
            uploads = uploads,
            subagents = (o["subagents"] as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let(::parseSubagent) }?.toPersistentList(),
            status = null,
            sessionId = o["sessionId"].asIntOrNull(),
            speaker = o["speaker"].asStringOrNull(),
            coordinationStepId = o["coordinationStepId"].asStringOrNull(),
            coordinationRunId = o["coordinationRunId"].asStringOrNull(),
            serverMessageId = o["serverMessageId"].asIntOrNull(),
            roomSequence = (o["roomSequence"] as? JsonPrimitive)?.longOrNull,
            roomOrder = (o["roomOrder"] as? JsonPrimitive)?.longOrNull,
            roomEventSequence = (o["roomEventSequence"] as? JsonPrimitive)?.longOrNull ?: 0,
            roomNotice = o["roomNotice"]?.takeUnless { it is JsonNull },
            isWorkerAnchor = o["isWorkerAnchor"].asStringOrNull() == "true",
            thinking = o["thinking"].asStringOrNull(),
            thinkingDone = true,
            thinkingRedacted = o["thinkingRedacted"].asStringOrNull() == "true",
            thinkingMs = (o["thinkingMs"] as? JsonPrimitive)?.longOrNull,
        )
    }

    /**
     * A `skyfall_arm` SSE payload — Speda opened a launch countdown.
     *
     * Parsed by hand like everything else here rather than through a serializer,
     * so the view model needs no Json instance of its own. Returns null on
     * anything that does not carry a project id: a malformed arm must leave the
     * screen unopened, never open a countdown for an unnamed target.
     */
    fun skyfallArmFrom(e: JsonElement): SkyfallArm? {
        val o = e as? JsonObject ?: return null
        val id = o["project_id"].asStringOrNull().orEmpty()
        if (id.isEmpty()) return null
        return SkyfallArm(
            projectId = id,
            name = o["name"].asStringOrNull().orEmpty(),
            description = o["description"].asStringOrNull().orEmpty(),
            method = o["method"].asStringOrNull() ?: "POST",
            url = o["url"].asStringOrNull().orEmpty(),
            countdownSeconds = o["countdown_seconds"].asIntOrNull() ?: 10,
            armedAt = o["armed_at"].asStringOrNull().orEmpty(),
        )
    }

    /**
     * A `permission_request` SSE payload — a peer's safety gate stopped an
     * irreversible operation and is waiting on the owner. Returns null on
     * anything with no ask_id: a card with nothing to answer for is not a card.
     */
    fun permissionAskFrom(e: JsonElement): PendingAsk? {
        val o = e as? JsonObject ?: return null
        val askId = o["ask_id"].asStringOrNull().orEmpty()
        if (askId.isEmpty()) return null
        return PendingAsk(
            askId = askId,
            agentId = o["agent_id"].asStringOrNull().orEmpty(),
            tool = o["tool"].asStringOrNull().orEmpty(),
            actionKey = o["action_key"].asStringOrNull().orEmpty(),
            reason = o["reason"].asStringOrNull().orEmpty(),
            jobId = o["job_id"].asStringOrNull().orEmpty(),
            chatId = o["chat_id"].asStringOrNull(),
            secondsLeft = (o["seconds_left"] as? JsonPrimitive)?.content?.toDoubleOrNull() ?: 0.0,
        )
    }

    /** Parse a single tool/file from an SSE `data` element (tool / file events). */
    fun toolFrom(e: JsonElement): ToolBadge? = (e as? JsonObject)?.let(::parseTool)
    fun fileFrom(e: JsonElement): FileMeta? = (e as? JsonObject)?.let(::parseFile)

    fun parseSubagent(o: JsonObject): SubagentRun? {
        val id = o["id"].asStringOrNull() ?: o["executionId"].asStringOrNull() ?: o["execution_id"].asStringOrNull() ?: return null
        val status = o["status"].asStringOrNull()
        return SubagentRun(id = id, agent = o["agent"].asStringOrNull().orEmpty(), label = o["label"].asStringOrNull().orEmpty(),
            prompt = o["prompt"].asStringOrNull(), report = o["report"].asStringOrNull(), source = o["source"].asStringOrNull(),
            running = o["running"].asStringOrNull()?.let { it == "true" } ?: (status in setOf("queued", "running", "staging", "waiting_input", "waiting_dependency")),
            ok = o["ok"].asStringOrNull()?.let { it == "true" }, status = status, model = o["model"].asStringOrNull(),
            executionId = o["executionId"].asStringOrNull() ?: o["execution_id"].asStringOrNull(),
            ownerAgent = o["ownerAgent"].asStringOrNull() ?: o["owner_agent"].asStringOrNull(),
            workerRole = o["workerRole"].asStringOrNull() ?: o["role"].asStringOrNull(),
            callsign = o["callsign"].asStringOrNull(),
            executionType = o["executionType"].asStringOrNull() ?: o["execution_type"].asStringOrNull(),
            canInterrupt = (o["canInterrupt"] ?: o["can_interrupt"]).asStringOrNull()?.let { it == "true" },
            canMessage = (o["canMessage"] ?: o["can_message"]).asStringOrNull()?.let { it == "true" },
            lastSequence = ((o["lastSequence"] ?: o["last_sequence"]) as? JsonPrimitive)?.longOrNull,
            activityPartial = o["activityPartial"].asStringOrNull() == "true",
            seenEventIds = (o["seenEventIds"] as? JsonArray).orEmpty().mapNotNull { it.asStringOrNull() }.toPersistentList(),
            steps = (o["steps"] as? JsonArray).orEmpty().mapNotNull { step -> (step as? JsonObject)?.let {
                SubagentStep(kind = it["kind"].asStringOrNull() ?: return@let null,
                    text = it["text"].asStringOrNull(), tool = it["tool"].asStringOrNull(), input = it["input"], result = it["result"].asStringOrNull(),
                    toolCallId = it["toolCallId"].asStringOrNull() ?: it["tool_call_id"].asStringOrNull())
            } }.toPersistentList())
    }

    private fun parseTool(o: JsonObject): ToolBadge = ToolBadge(
        id = o["id"].asStringOrNull() ?: randomId(),
        name = o["name"].asStringOrNull().orEmpty(),
        input = o["input"]?.takeUnless { it is JsonNull },
        result = o["result"].asStringOrNull(),
        afterChars = o["afterChars"].asIntOrNull(),
        displayName = o["display_name"].asStringOrNull(),
    )

    private fun parseFile(o: JsonObject): FileMeta = FileMeta(
        name = o["name"].asStringOrNull().orEmpty(),
        title = o["title"].asStringOrNull() ?: o["name"].asStringOrNull().orEmpty(),
        kind = o["kind"].asStringOrNull().orEmpty(),
        size = o["size"].asLong(),
        url = o["url"].asStringOrNull().orEmpty(),
    )

    /** Encode a transcript for the offline cache (we own this shape). */
    fun encodeArray(messages: List<ChatMessage>): JsonArray = buildJsonArray {
        for (m in messages) add(encodeMessage(m))
    }

    private fun encodeMessage(m: ChatMessage): JsonObject = buildJsonObject {
        put("id", m.id)
        put("role", if (m.role == Role.User) "user" else "assistant")
        put("content", m.content)
        // Drop volatile live flags so a reload never rehydrates a spinning bubble.
        put("isError", m.isError)
        m.errorNote?.let { put("errorNote", it) }
        m.sessionId?.let { put("sessionId", it) }
        m.speaker?.let { put("speaker", it) }
        m.coordinationStepId?.let { put("coordinationStepId", it) }
        m.coordinationRunId?.let { put("coordinationRunId", it) }
        m.serverMessageId?.let { put("serverMessageId", it) }
        m.roomSequence?.let { put("roomSequence", it) }
        m.roomOrder?.let { put("roomOrder", it) }
        put("roomEventSequence", m.roomEventSequence)
        m.roomNotice?.let { put("roomNotice", it) }
        put("isWorkerAnchor", m.isWorkerAnchor)
        m.thinking?.let { put("thinking", it) }
        put("thinkingRedacted", m.thinkingRedacted)
        m.thinkingMs?.let { put("thinkingMs", it) }
        put("tools", buildJsonArray {
            for (t in m.tools) add(buildJsonObject {
                put("id", t.id)
                put("name", t.name)
                t.input?.let { put("input", it) }
                t.result?.let { put("result", it) }
                t.afterChars?.let { put("afterChars", it) }
                t.displayName?.let { put("display_name", it) }
            })
        })
        m.subagents?.let { runs -> put("subagents", buildJsonArray {
            for (run in runs) add(buildJsonObject {
                put("id", run.id); put("agent", run.agent); put("label", run.label); put("running", run.running)
                run.prompt?.let { put("prompt", it) }; run.report?.let { put("report", it) }; run.ok?.let { put("ok", it) }
                run.source?.let { put("source", it) }; run.executionId?.let { put("executionId", it) }
                run.ownerAgent?.let { put("ownerAgent", it) }; run.workerRole?.let { put("workerRole", it) }; run.callsign?.let { put("callsign", it) }
                run.executionType?.let { put("executionType", it) }; run.status?.let { put("status", it) }; run.model?.let { put("model", it) }
                run.canInterrupt?.let { put("canInterrupt", it) }; run.canMessage?.let { put("canMessage", it) }
                run.lastSequence?.let { put("lastSequence", it) }
                put("activityPartial", run.activityPartial)
                put("seenEventIds", buildJsonArray { for (id in run.seenEventIds) add(id) })
                put("steps", buildJsonArray { for (step in run.steps) add(buildJsonObject {
                    put("kind", step.kind); step.tool?.let { put("tool", it) }; step.text?.let { put("text", it) }
                    step.input?.let { put("input", it) }; step.result?.let { put("result", it) }; step.toolCallId?.let { put("toolCallId", it) }
                }) })
            })
        }) }
        m.files?.let { files ->
            put("files", buildJsonArray {
                for (f in files) add(buildJsonObject {
                    put("name", f.name); put("title", f.title); put("kind", f.kind)
                    put("size", f.size); put("url", f.url)
                })
            })
        }
        m.images?.let { imgs -> put("images", buildJsonArray { for (s in imgs) add(s) }) }
    }

    // ── coercion helpers (server field types vary) ──────────────────────────
    private fun JsonElement?.asStringOrNull(): String? {
        val p = this as? JsonPrimitive ?: return null
        return if (p is JsonNull) null else p.content
    }

    private fun JsonElement?.asIntOrNull(): Int? = (this as? JsonPrimitive)?.intOrNull

    private fun JsonElement?.asLong(): Long = (this as? JsonPrimitive)?.longOrNull ?: 0L

    private fun JsonArray?.orEmpty(): JsonArray = this ?: EMPTY

    private val EMPTY = JsonArray(emptyList())

    private fun randomId(): String = UUID.randomUUID().toString().replace("-", "").take(8)
}
