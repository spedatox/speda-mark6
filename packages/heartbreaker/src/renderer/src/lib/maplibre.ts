// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * The only place the renderer may import MapLibre from.
 *
 * MapLibre 6 decodes tiles in a worker that ships as a SEPARATE file, which it
 * looks for beside its own module, and only over http(s). Bundling moves the
 * module and leaves the worker behind, and the desktop app runs on app://, so
 * no tile was ever decoded: pins on a black box, "basemap offline". Vite bundles
 * the worker through `?worker&url`, and MapLibre has to be told where it went
 * before the first map is built.
 */
import { setWorkerUrl } from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import 'maplibre-gl/dist/maplibre-gl.css'

setWorkerUrl(workerUrl)

export * from 'maplibre-gl'
