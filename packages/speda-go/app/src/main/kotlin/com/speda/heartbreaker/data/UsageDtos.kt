// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Token ledger (Igor /usage) — mirrors lib/usage.ts on desktop. */
@Serializable
data class UsageGroup(
    val key: String = "",
    val calls: Long = 0,
    @SerialName("input_tokens") val inputTokens: Long = 0,
    @SerialName("cached_tokens") val cachedTokens: Long = 0,
    @SerialName("output_tokens") val outputTokens: Long = 0,
    @SerialName("reasoning_tokens") val reasoningTokens: Long = 0,
    @SerialName("cost_microdollars") val costMicrodollars: Long = 0,
    @SerialName("rejected_calls") val rejectedCalls: Long = 0,
    @SerialName("unpriced_calls") val unpricedCalls: Long = 0,
    @SerialName("unreported_calls") val unreportedCalls: Long = 0,
    @SerialName("missed_calls") val missedCalls: Long = 0,
)

@Serializable
data class UsageTurn(
    val turn: String,
    @SerialName("agent_id") val agentId: String = "",
    val purpose: String = "",
    val detail: String? = null,
    @SerialName("created_at") val createdAt: String = "",
    val calls: Long = 0,
    @SerialName("input_tokens") val inputTokens: Long = 0,
    @SerialName("cached_tokens") val cachedTokens: Long = 0,
    @SerialName("cost_microdollars") val costMicrodollars: Long = 0,
)

@Serializable
data class UsagePart(val kind: String, @SerialName("estimated_tokens") val estimatedTokens: Long = 0)

@Serializable
data class UsageSummary(
    val totals: UsageGroup = UsageGroup(),
    val groups: Map<String, List<UsageGroup>> = emptyMap(),
    val turns: List<UsageTurn> = emptyList(),
    val composition: List<UsagePart> = emptyList(),
)

@Serializable
data class UsageCall(
    val id: String,
    @SerialName("created_at") val createdAt: String = "",
    val model: String = "",
    @SerialName("agent_id") val agentId: String = "",
    val purpose: String = "",
    val detail: String? = null,
    @SerialName("request_id") val requestId: String? = null,
    val step: Int? = null,
    val status: String = "",
    @SerialName("error_code") val errorCode: String? = null,
    val reported: Boolean = false,
    @SerialName("input_tokens") val inputTokens: Long = 0,
    @SerialName("cached_tokens") val cachedTokens: Long = 0,
    @SerialName("output_tokens") val outputTokens: Long = 0,
    @SerialName("reasoning_tokens") val reasoningTokens: Long = 0,
    @SerialName("cost_microdollars") val costMicrodollars: Long? = null,
    @SerialName("duration_ms") val durationMs: Long? = null,
    @SerialName("request_bytes") val requestBytes: Long = 0,
    val parts: Map<String, Long>? = null,
    @SerialName("cache_reason") val cacheReason: String? = null,
    @SerialName("cache_changed") val cacheChanged: String? = null,
    @SerialName("reusable_tokens") val reusableTokens: Long? = null,
    @SerialName("idle_seconds") val idleSeconds: Long? = null,
)
