// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem.brand

import com.speda.heartbreaker.designsystem.theme.ThemeTokens

/**
 * ════════════════════════════════════════════════════════════════════════════
 *  Agent identity on Android. Colours are generated from theme.ts; the rest is
 *  the mirror of profile/brands.ts, profile/warroom.ts and lib/agents.ts.
 *
 *  Mirror of backend Rule 10 / plan principle 4: brands, accents and taglines
 *  live HERE and nowhere else in the app. One accent hex per agent feeds
 *  ThemeEngine, which expands it into the whole palette.
 * ════════════════════════════════════════════════════════════════════════════
 */
data class Brand(
    val agentId: String,
    val name: String,
    val modelNumber: String,
    val userName: String,
    val tagline: String,
    val avatarInitial: String,
    /** The ONE accent colour; theme.ts/ThemeEngine expands it into the palette. */
    val accent: String,
)

object Brands {

    const val DEFAULT_AGENT = "speda"

    /** One entry per agent — verbatim from profile/brands.ts. */
    val BRANDS: Map<String, Brand> = aliasMap(linkedMapOf(
        "speda" to Brand("speda", "Speda", "Mark VI", "Ahmet Erol", "Main Assistant", "S", ThemeTokens.AGENTS.getValue("speda")),
        "ultron" to Brand("ultron", "Ultron", "Mark III", "Ahmet Erol", "Academy and Work Operations", "U", ThemeTokens.AGENTS.getValue("ultron")),
        "scourge" to Brand("scourge", "Scourge", "Mark II", "Ahmet Erol", "Cyber Security & Threat Intelligence", "C", ThemeTokens.AGENTS.getValue("scourge")),
        "sentinel" to Brand("sentinel", "Sentinel", "Mark II", "Ahmet Erol", "Finance & Budget Intelligence", "S", ThemeTokens.AGENTS.getValue("sentinel")),
        "atomix" to Brand("atomix", "Atomix", "Mark I", "Ahmet Erol", "Personal Health & Wellness", "A", ThemeTokens.AGENTS.getValue("atomix")),
        "nightcrawler" to Brand("nightcrawler", "Friday", "Mark III", "Ahmet Erol", "OSINT & Web Surveillance", "F", ThemeTokens.AGENTS.getValue("nightcrawler")),
        "optimus" to Brand("optimus", "Optimus", "Mark III", "Ahmet Erol", "Systems, Code & Infrastructure", "O", ThemeTokens.AGENTS.getValue("optimus")),
        "orion" to Brand("orion", "Orion", "Mark I", "Ahmet Erol", "Mark VI Maintenance & Memory Custodian", "O", ThemeTokens.AGENTS.getValue("orion")),
    ))

    /**
     * The House Party Protocol brand — deliberately NOT in [BRANDS] so it never
     * appears in the agent switcher. The app swaps into this profile while the
     * protocol is engaged (mirror of profile/warroom.ts). The amber accent is
     * only the resting base; the party cycle owns the palette while engaged.
     */
    val WARROOM = Brand(
        agentId = "warroom",
        name = "HOUSE PARTY",
        modelNumber = "PROTOCOL",
        userName = "Ahmet Erol",
        tagline = "All-Hands Command — Full Roster Engaged",
        avatarInitial = "W",
        accent = ThemeTokens.AGENTS.getValue("warroom"),
    )

    /** The in-process roster, commander first — drives the war-room rail
     *  (lib/agents.ts ROSTER). */
    val ROSTER = listOf("speda", "sentinel", "nightcrawler", "ultron", "scourge", "atomix", "optimus", "orion")

    /** Comms-UI accent per agent (lib/agents.ts AGENT_COLORS). Includes the
     *  broadcast/warroom amber which is not a switchable brand. */
    val AGENT_COLORS: Map<String, String> = ThemeTokens.AGENTS + mapOf(
        "friday" to ThemeTokens.AGENTS.getValue("nightcrawler"),
        "all" to ThemeTokens.AGENTS.getValue("warroom"),
    )

    /**
     * House Party colour parade — ROSTER order, mirroring the PARTY_COLORS array
     * in theme.ts and the hbPartyCycle keyframe. The palette drifts through
     * these while the protocol is engaged.
     */
    val PARTY_COLORS = ROSTER.map(ThemeTokens.AGENTS::getValue)

    fun agentColor(id: String): String = AGENT_COLORS[id] ?: ThemeTokens.UNKNOWN_AGENT

    fun monogram(id: String): String = (if (id == "nightcrawler" || id == "friday") "Friday" else id).take(2).uppercase()
}

/** Alias reads preserve the historical key and avoid duplicate enumeration. */
internal fun <V> aliasMap(values: Map<String, V>): Map<String, V> = object : Map<String, V> by values {
    override fun get(key: String): V? = values[if (key == "friday") "nightcrawler" else key]
    override fun containsKey(key: String): Boolean = values.containsKey(if (key == "friday") "nightcrawler" else key)
}
