// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem.theme

/**
 * Backgrounds SPEDA Go decides for itself. The palette is not here: it is written in
 * packages/heartbreaker/src/renderer/src/profile/theme.ts and generated into
 * [ThemeTokens] and [Tone].
 */
internal object BaseTokens {

    /**
     * Body background.
     *
     * MOBILE DEVIATION (deliberate): the web's static 160° gradient runs
     * near-black petrol to near-black — very dark, but every pixel is lit.
     * On the OLED panels this ships to, a true-black pixel is switched OFF, so a
     * flat black base costs no power across the ~90% of the screen that is
     * background. The colour and depth come from the ambient blobs on top, which
     * is where the design's interest lives anyway.
     */
    val BODY_GRADIENT_STOPS = listOf(
        0.0f to ThemeTokens.BLACK,
        1.0f to ThemeTokens.BLACK,
    )
    const val BODY_GRADIENT_ANGLE_DEG = 160.0f
}
