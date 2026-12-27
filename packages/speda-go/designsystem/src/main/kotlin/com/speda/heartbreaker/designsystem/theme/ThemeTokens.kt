// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

// Generated from packages/heartbreaker/src/renderer/src/profile/theme.ts. Do not edit; run `npm run theme`.

package com.speda.heartbreaker.designsystem.theme

import androidx.compose.ui.graphics.Color

/** The structure tables the [ThemeEngine] re-hues for each agent. */
object ThemeTokens {
    val AGENTS: Map<String, String> = linkedMapOf(
        "speda" to "#36abca",
        "sentinel" to "#d99c44",
        "nightcrawler" to "#9165e6",
        "ultron" to "#9e9e9e",
        "scourge" to "#d8483c",
        "atomix" to "#3fae74",
        "optimus" to "#2f4f8f",
        "orion" to "#e0703a",
        "warroom" to "#f2b75c",
    )

    val BASE_HEX: Map<String, String> = linkedMapOf(
        "--hb-void" to "#05070a",
        "--hb-base" to "#080b10",
        "--hb-petrol" to "#0e1319",
        "--hb-steel" to "#161d26",
        "--hb-text" to "#dbe6ec",
        "--hb-text-dim" to "#93a6b1",
        "--hb-text-faint" to "#5d6f7a",
        "--bg-code" to "#0a0f15",
        "--bg-code-header" to "#0e141b",
        "--hb-icon" to "#7c8f9b",
        "--hb-icon-dim" to "#5d6f7a",
        "--hb-icon-bright" to "#93a6b1",
    )

    /** Base colour, then alpha as the exact string JavaScript prints. */
    val BASE_RGBA: Map<String, Pair<String, String>> = linkedMapOf(
        "--hb-line" to ("#dbe6ec" to "0.08"),
        "--hb-line-bright" to ("#7fa4c4" to "0.3"),
        "--hb-edge-bright" to ("#a9c6dc" to "0.4"),
        "--bg-sidebar" to ("#0a0e14" to "0.55"),
        "--bg-hover" to ("#bed7eb" to "0.06"),
        "--bg-input" to ("#0a0e14" to "0.5"),
        "--bg-user-bubble" to ("#7fa4c4" to "0.16"),
        "--scrollbar-thumb" to ("#7fa4c4" to "0.28"),
        "--scrollbar-thumb-hover" to ("#a9c6dc" to "0.55"),
        "--glass-tint" to ("#e6eef6" to "0.07"),
        "--glass-tint-2" to ("#e6eef6" to "0.02"),
        "--glass-tint-hi" to ("#e6eef6" to "0.12"),
        "--glass-fill" to ("#070b11" to "0.42"),
        "--glass-menu" to ("#0b1016" to "0.95"),
    )

    const val WHITE = "#ffffff"
    const val BLACK = "#000000"
    const val VOID_GREY = "#050505"
    const val UNKNOWN_AGENT = "#5d7f8a"

    /** The resting glass rim: neutral white, never re-hued. */
    const val EDGE = "rgba(255, 255, 255, 0.1)"
}

/** Agent accents as Compose colours. */
object AgentTone {
    val speda = Color(0xFF36ABCA)
    val sentinel = Color(0xFFD99C44)
    val nightcrawler = Color(0xFF9165E6)
    val ultron = Color(0xFF9E9E9E)
    val scourge = Color(0xFFD8483C)
    val atomix = Color(0xFF3FAE74)
    val optimus = Color(0xFF2F4F8F)
    val orion = Color(0xFFE0703A)
    val warroom = Color(0xFFF2B75C)
}

/** Fixed colours that carry their own meaning, the same for every agent. */
object Tone {
    val white = Color(0xFFFFFFFF)
    val black = Color(0xFF000000)
    val inkVoid = Color(0xFF020408)
    val inkBase = Color(0xFF080B10)
    val inkNight = Color(0xFF05080A)
    val inkWell = Color(0xFF060C12)
    val inkPanel = Color(0xFF0C1018)
    val inkTeal = Color(0xFF04121A)
    val inkSlab = Color(0xFF0A1420)
    val inkRaised = Color(0xFF161A24)
    val inkField = Color(0xFF101B25)
    val inkDot = Color(0xFF162A33)
    val inkMuted = Color(0xFF333333)
    val inkBlood = Color(0xFF090304)
    val inkBloodRaised = Color(0xFF1C1416)
    val textIce = Color(0xFFECF6F9)
    val textFrost = Color(0xFFDCEDF3)
    val textCode = Color(0xFFCFE7EE)
    val textMist = Color(0xFFE6EDF3)
    val textTitle = Color(0xFFEEF7FA)
    val textBubble = Color(0xFFE7F0F5)
    val textActive = Color(0xFFEAF3F7)
    val textBrand = Color(0xFFEAF6FA)
    val textHeading = Color(0xFFE9F5F9)
    val textCell = Color(0xFFD7EEF5)
    val textSelected = Color(0xFFEAFAFF)
    val sheenFrom = Color(0xFFE8F0F6)
    val textField = Color(0xFFEDF4FA)
    val textMinor = Color(0xFF9BBAC5)
    val textGutter = Color(0xFF46818F)
    val wash = Color(0xFFC6DAEB)
    val washPill = Color(0xFFA0C8D7)
    val washOption = Color(0xFF9EBDCA)
    val clock = Color(0xFFDBE6EC)
    val fieldEdge = Color(0xFF384858)
    val cyan = Color(0xFF36ABCA)
    val steel = Color(0xFF7FA4C4)
    val ice = Color(0xFF5FCCE6)
    val iceLink = Color(0xFF8EE6F5)
    val iceLive = Color(0xFFBFE6F2)
    val iceLabel = Color(0xFF9ADBE8)
    val iceNote = Color(0xFF9AC8D7)
    val caret = Color(0xFF96E1F5)
    val caretGlow = Color(0xFFBEEBFA)
    val signal = Color(0xFF00A3FF)
    val greyText = Color(0xFF9AA0A6)
    val greyLabel = Color(0xFF8B949E)
    val greyBright = Color(0xFFC9D1D9)
    val greyNote = Color(0xFFC3CAD3)
    val greyDim = Color(0xFF5F6368)
    val greyOff = Color(0xFF4A4E52)
    val greyFaint = Color(0xFF6E7681)
    val amber = Color(0xFFD99C44)
    val amberBright = Color(0xFFF2B75C)
    val amberText = Color(0xFFD3A04A)
    val amberEdge = Color(0xFFD39A3A)
    val amberWatch = Color(0xFFD9A441)
    val amberSoft = Color(0xFFE5B07C)
    val amberFolder = Color(0xFFD29922)
    val orangeEdit = Color(0xFFFB923C)
    val red = Color(0xFFC84A3A)
    val alarm = Color(0xFFD8483C)
    val lockdown = Color(0xFFE8564A)
    val emergency = Color(0xFFE0533D)
    val dangerText = Color(0xFFE5897C)
    val dangerSoft = Color(0xFFE88A7C)
    val dangerCoral = Color(0xFFF28484)
    val dangerOffline = Color(0xFFD98A7A)
    val dangerOfflineText = Color(0xFF7D6660)
    val dangerOfflineFill = Color(0xFF56221E)
    val dangerFailed = Color(0xFFE5484D)
    val dangerPrompt = Color(0xFFFF6B80)
    val dangerUrgent = Color(0xFFFF6A58)
    val dangerDelete = Color(0xFFFF6B6B)
    val dangerTool = Color(0xFFFF5A5A)
    val dangerDeep = Color(0xFFA03228)
    val dangerParty = Color(0xFFE8A196)
    val dangerClose = Color(0xFFE81123)
    val dangerError = Color(0xFFF87171)
    val daybreak = Color(0xFFE69883)
    val green = Color(0xFF4FA377)
    val greenOn = Color(0xFF5CC98F)
    val greenBudget = Color(0xFF5FC78F)
    val greenText = Color(0xFF8FDCB3)
    val greenPass = Color(0xFF7FD6A2)
    val greenAdded = Color(0xFF4ADE80)
    val diffAdded = Color(0xFF86EFAC)
    val diffRemoved = Color(0xFFFCA5A5)
    val tokenInserted = Color(0xFF8FD39A)
    val tagGreen = Color(0xFF51CF66)
    val tagBlue = Color(0xFF4DABF7)
    val tagPink = Color(0xFFE599F7)
    val tagYellow = Color(0xFFFFD43B)
    val tagTeal = Color(0xFF20C997)
    val chartGold = Color(0xFFE8B96C)
    val chartViolet = Color(0xFFB8A3E8)
    val filePdf = Color(0xFFE88A7C)
    val filePdfDeep = Color(0xFFA9463A)
    val fileDoc = Color(0xFF7FA4C4)
    val fileDocDeep = Color(0xFF3D5872)
    val fileSlides = Color(0xFFE0A86C)
    val fileSlidesDeep = Color(0xFFA06B32)
    val fileSheet = Color(0xFF7FC79F)
    val fileSheetDeep = Color(0xFF3F7A5C)
    val fileOther = Color(0xFFA9C6DC)
    val fileOtherDeep = Color(0xFF5B7691)
    val mapGround = Color(0xFF070B10)
    val mapWater = Color(0xFF0B1A22)
    val mapLand = Color(0xFF0D141B)
    val mapLandEdge = Color(0xFF13202A)
    val mapStreet = Color(0xFF243543)
    val mapRoad = Color(0xFF314654)
    val mapHighway = Color(0xFF2C5566)
    val mapBorder = Color(0xFF2A3A45)
    val mapLabel = Color(0xFF8FB6C6)
    val mapLabelMinor = Color(0xFF6F97A8)
    val mapHalo = Color(0xFF050A0E)
    val mapRouteCase = Color(0xFF0A1A22)
    val mapRouteDim = Color(0xFF1D5D70)
    val mapPanel = Color(0xFF060E16)
    val mapHere = Color(0xFF4DA3FF)
    val mapHereText = Color(0xFFCFE6FF)
    val trafficClear = Color(0xFF3FD08A)
    val trafficSlow = Color(0xFFE8B53C)
    val trafficJam = Color(0xFFE0533D)
    val googleBlue = Color(0xFF4285F4)
    val googleGreen = Color(0xFF34A853)
    val googleYellow = Color(0xFFFBBC05)
    val googleRed = Color(0xFFEA4335)
    val microsoft = Color(0xFF4F8FF7)
    val microsoftRed = Color(0xFFF25022)
    val microsoftGreen = Color(0xFF7FBA00)
    val microsoftBlue = Color(0xFF00A4EF)
    val microsoftYellow = Color(0xFFFFB900)
    val goCard = Color(0xFF081018)
    val goSelectedText = Color(0xFFF3E2C4)
    val goAmberText = Color(0xFFF6D9A8)
    val goUnknownAgent = Color(0xFF5D7F8A)
    val goHover = Color(0xFFBED7EB)
    val goChartViolet = Color(0xFF9B72CF)
    val goPaper = Color(0xFFF7F7F8)
}
