// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * MapBlock — Stark inline map + navigation renderer (desktop parity with the
 * Android ui/prose/MapBlock.kt).
 *
 * Triggered by ```map code blocks in markdown. Speda emits JSON matching the
 * fence contract in prompts/core/06_visual_output.md. Rendered with MapLibre GL
 * (our own Stark dark style over OpenFreeMap vector tiles — no Google Play
 * Services, no Maps key on the client).
 *
 * The card is a working map, not a picture of one: routes switch from a header
 * strip, the drawn line is coloured by live congestion the way Google's is,
 * every place is tappable and opens its own record (address, hours, phone,
 * website, its own NAVIGATE), and the turn list is one click away. Handing off
 * to Google Maps stays available — it is no longer the only thing you can do.
 *
 * ── Spec format ────────────────────────────────────────────────────────────
 * {
 *   "title": "ROUTE_HOME",
 *   "center": { "lat": 41.04, "lng": 29.01 }, "zoom": 12,
 *   "markers": [{ "lat", "lng", "label"?, "kind": "origin|destination|poi|pin", "subtitle"? }],
 *   "routes":  [{ "routeId": "r_…", "label"?, "durationMin"?, "noTrafficMin"?,
 *                 "distanceKm"?, "mode": "drive", "primary": true }],
 *   "places":  "pl_…",                      // whole find_places result set, by id
 *   "navigate": { "lat", "lng", "mode": "drive", "label"? }, "autoNavigate": false
 * }
 *
 * Geometry, congestion, turn lists and place records are all fetched from Igor
 * by id — never transcribed by the model. See app/models/route.py and
 * app/models/place.py for why that rule exists.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { looksIncomplete } from '../lib/partialJson'
import { useChatContext } from '../store/chat'
import { Skeleton, SkeletonText } from './Skeleton'
import { fade, tones, white } from '../profile/theme'

/* ── Spec types ─────────────────────────────────────────────────────────────── */

interface LatLng { lat: number; lng: number }
interface MapMarker extends LatLng { label?: string; kind?: string; subtitle?: string }

/** One congestion band, addressing points of the DECODED polyline. */
interface TrafficBand { start: number; end: number; speed: 'NORMAL' | 'SLOW' | 'TRAFFIC_JAM' }
/** One ride of a transit trip: the line, where to board and leave, and when. */
interface TransitLeg {
  line?: string; lineName?: string; vehicle?: string; vehicleName?: string
  color?: string; textColor?: string; agency?: string; headsign?: string
  from?: string; to?: string; depart?: string; arrive?: string; stops?: number
}
interface RouteStep {
  instruction: string; maneuver?: string; distanceM?: number; durationMin?: number
  travelMode?: string; transit?: TransitLeg
}
interface ViaStop extends LatLng { label?: string }

interface MapRoute {
  /** Inline geometry. Absent on current fences — see routeId. */
  polyline?: string
  /**
   * Server-held geometry reference ("r_1a2b3c4d"), resolved via
   * GET /navigation/route/{id}. The polyline stopped travelling through the
   * model because one mistyped character in 500 still parses, still looks like
   * a road, and ends somewhere else entirely (app/models/route.py).
   */
  routeId?: string
  label?: string; durationMin?: number; noTrafficMin?: number
  distanceKm?: number; mode?: string; primary?: boolean
  /** Filled in by the routeId fetch, never by the model. */
  traffic?: TrafficBand[]
  steps?: RouteStep[]
  origin?: LatLng; destination?: LatLng
  originLabel?: string; destLabel?: string
  via?: ViaStop[]
  /** Google's own notes on the route, e.g. "This route has tolls." */
  warnings?: string[]
  avoid?: string[]
  /** Local HH:MM. leaveBy/arriveBy only when the owner gave a deadline. */
  departAt?: string; arriveAt?: string; leaveBy?: string; arriveBy?: string
  googleMapsUrl?: string
}

/** A find_places result, fetched whole from GET /navigation/places/{id}. */
interface MapPlace {
  placeId?: string; name: string; lat: number; lng: number
  address?: string; category?: string; summary?: string; status?: string
  rating?: number; reviews?: number; openNow?: boolean; hours?: string[]
  priceLevel?: string; phone?: string; website?: string; mapsUri?: string
  distanceKm?: number
  /** Real travel time / road distance from the search centre (Google routing). */
  travelMin?: number; travelKm?: number; travelMode?: string
  /** Minutes this stop adds to a route, for along-route searches. */
  detourMin?: number
  wheelchair?: boolean; cashOnly?: boolean
}

interface MapNavigate extends LatLng { mode?: string; label?: string }
interface MapSpec {
  title?: string; center?: LatLng; zoom?: number; height?: number
  markers?: MapMarker[]; routes?: MapRoute[]; navigate?: MapNavigate; autoNavigate?: boolean
  /** placesId — the entire result set of one find_places call. */
  places?: string
}

/* ── Traffic palette ─────────────────────────────────────────────────────────── */

/**
 * Google's own colours, near enough that the owner reads them without a key:
 * green is moving, amber is slow, red is stopped. Deliberately NOT the agent
 * accent — congestion is the one thing on this card that must mean the same
 * regardless of which agent is speaking.
 */
const TRAFFIC_COLORS: Record<string, string> = {
  NORMAL: tones.trafficClear,
  SLOW: tones.trafficSlow,
  TRAFFIC_JAM: tones.trafficJam,
}
const TRAFFIC_WORDS: Record<string, string> = {
  NORMAL: 'CLEAR', SLOW: 'SLOW', TRAFFIC_JAM: 'JAM',
}

/* ── Fence repair ────────────────────────────────────────────────────────────── */

/**
 * Make `polyline` values JSON-safe before parsing the fence.
 *
 * Google's encoded polylines legitimately contain `\` — byte 92 sits inside the
 * encoding alphabet, and a real Bursa route came back as `...KgB\}KJeC...`. Old
 * fences (written before routeIds) copied the polyline verbatim, so the `\`
 * lands in the JSON string raw. Two things then go wrong:
 *
 *   `\}`  → invalid escape  → JSON.parse throws  → MAP // PARSE ERROR
 *   `\t`  → VALID escape    → parses "fine"      → polyline silently corrupted,
 *                                                  and a WRONG route is drawn
 *
 * The second is the dangerous one: it fails silently, ~650 m off, with no error.
 * So we cannot simply try/catch — the value has to be treated as a literal.
 *
 * We rewrite only `"polyline": "..."` values, doubling every backslash so the
 * parser hands back the exact bytes the encoder produced. Every other field
 * (labels, titles) keeps normal JSON escaping.
 *
 * NOT idempotent, by nature — it treats its input as unescaped. Apply it exactly
 * once, to the raw fence text, immediately before JSON.parse.
 */
function repairFence(raw: string): string {
  return raw.replace(
    /("polyline"\s*:\s*")((?:[^"\\]|\\.)*)(")/g,
    (_m, head: string, value: string, tail: string) =>
      head + value.replace(/\\/g, '\\\\') + tail,
  )
}

/**
 * A fence body written as bare members — `"places": "pl_…"` with no braces —
 * is an object the model forgot to close over. Tools once printed exactly that
 * line with "copy it exactly", and the card showed MAP // PARSE ERROR on a
 * perfectly good result. Wrapping it is unambiguous: a body that starts with a
 * quoted key and is not already an object or array has only one reading.
 */
function wrapBareMembers(raw: string): string {
  const t = raw.trim()
  return t.startsWith('"') && /^"[^"]*"\s*:/.test(t) ? `{${t}}` : raw
}

/* ── Spec sanitising ─────────────────────────────────────────────────────────── */

/** A usable point: an object with finite lat/lng (numbers or numeric strings). */
function asPoint(v: unknown): LatLng | undefined {
  if (!v || typeof v !== 'object') return undefined
  const o = v as Record<string, unknown>
  const lat = Number(o.lat), lng = Number(o.lng)
  return Number.isFinite(lat) && Number.isFinite(lng) && o.lat !== null && o.lng !== null
    ? { lat, lng } : undefined
}

/**
 * Hold the model's fence to the contract before anything renders it.
 *
 * The fence is model-written JSON, so any field can arrive in the wrong shape:
 * a real one set `"navigate": "Genç İHH Binası"` — a name, not a point — and
 * the footer's `lat.toFixed` took the whole card down with MAP // RENDER FAILED.
 * Every point is checked here once; a malformed one is dropped, never drawn,
 * and the card falls back to what the stored route itself knows.
 */
function sanitizeSpec(raw: unknown): MapSpec | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const s = raw as Record<string, unknown>
  const nav = asPoint(s.navigate)
  const markers = Array.isArray(s.markers)
    ? (s.markers as unknown[]).flatMap(m => {
        const pt = asPoint(m)
        if (!pt) return []
        const o = m as Record<string, unknown>
        return [{
          ...pt,
          label: typeof o.label === 'string' ? o.label : undefined,
          kind: typeof o.kind === 'string' ? o.kind : undefined,
          subtitle: typeof o.subtitle === 'string' ? o.subtitle : undefined,
        }]
      })
    : []
  const routes = Array.isArray(s.routes)
    ? (s.routes as unknown[]).filter((r): r is MapRoute => !!r && typeof r === 'object' && !Array.isArray(r))
    : []
  const zoom = Number(s.zoom), height = Number(s.height)
  const navObj = nav ? s.navigate as Record<string, unknown> : undefined
  return {
    title: typeof s.title === 'string' ? s.title : undefined,
    center: asPoint(s.center),
    zoom: Number.isFinite(zoom) ? zoom : undefined,
    height: Number.isFinite(height) ? height : undefined,
    markers,
    routes,
    places: typeof s.places === 'string' && s.places ? s.places : undefined,
    navigate: nav && {
      ...nav,
      mode: typeof navObj?.mode === 'string' ? navObj.mode : undefined,
      label: typeof navObj?.label === 'string' ? navObj.label : undefined,
    },
    autoNavigate: s.autoNavigate === true,
  }
}

/**
 * The trip's own endpoints and stops as markers, from the stored route.
 *
 * The fence used to have to carry them, and usually didn't — so route cards
 * showed a line with no start or end. The route record already knows both.
 * Fence markers of the same kind win; these only fill the gap.
 */
function endpointMarkers(spec: MapSpec): MapMarker[] {
  const own = spec.markers ?? []
  const route = spec.routes?.find(r => asPoint(r.origin) || asPoint(r.destination))
  if (!route) return own
  const out = [...own]
  const o = asPoint(route.origin), d = asPoint(route.destination)
  if (o && !own.some(m => m.kind === 'origin')) out.push({ ...o, kind: 'origin', label: route.originLabel ?? 'START' })
  if (d && !own.some(m => m.kind === 'destination')) out.push({ ...d, kind: 'destination', label: route.destLabel ?? 'DESTINATION' })
  ;(route.via ?? []).forEach((v, i) => {
    const pt = asPoint(v)
    if (pt) out.push({ ...pt, kind: 'stop', label: v.label ?? `STOP ${i + 1}` })
  })
  return out
}

/* ── Google encoded-polyline decoder (port of domain/Polyline.kt) ────────────── */

function decodePolyline(encoded: string): [number, number][] {
  const points: [number, number][] = []
  let index = 0, lat = 0, lng = 0
  while (index < encoded.length) {
    let result = 0, shift = 0, b: number
    do { b = encoded.charCodeAt(index++) - 63; result |= (b & 0x1f) << shift; shift += 5 }
    while (b >= 0x20 && index < encoded.length)
    lat += (result & 1) ? ~(result >> 1) : result >> 1
    result = 0; shift = 0
    do { b = encoded.charCodeAt(index++) - 63; result |= (b & 0x1f) << shift; shift += 5 }
    while (b >= 0x20 && index < encoded.length)
    lng += (result & 1) ? ~(result >> 1) : result >> 1
    points.push([lng / 1e5, lat / 1e5]) // GeoJSON order: [lng, lat]
  }
  return points
}

/**
 * Cut a decoded line into one GeoJSON feature per congestion band.
 *
 * Bands are half-open point ranges over this exact coordinate array, so they are
 * only meaningful next to the geometry they were computed against — the reason
 * both arrive from the same fetch. Each slice keeps its neighbour's first point
 * (`end + 1`) so the coloured segments join instead of showing hairline gaps at
 * every speed change.
 *
 * Out-of-range or inverted bands are dropped rather than clamped: a band that
 * doesn't fit the line is a sign the two came from different routes, and drawing
 * it anyway would paint congestion onto the wrong road.
 */
function trafficFeatures(coords: [number, number][], bands: TrafficBand[]): GeoJSON.Feature[] {
  const out: GeoJSON.Feature[] = []
  for (const band of bands) {
    const start = Math.max(0, band.start)
    const end = Math.min(coords.length - 1, band.end)
    if (!(end > start)) continue
    out.push({
      type: 'Feature',
      properties: { speed: band.speed },
      geometry: { type: 'LineString', coordinates: coords.slice(start, end + 1) },
    })
  }
  return out
}

/* ── Stark style (verified OpenFreeMap endpoints; mirrors the Android asset) ──── */

export const STARK_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
  sources: { openmaptiles: { type: 'vector', url: 'https://tiles.openfreemap.org/planet' } },
  layers: [
    { id: 'background', type: 'background', paint: { 'background-color': tones.mapGround } },
    { id: 'water', type: 'fill', source: 'openmaptiles', 'source-layer': 'water', paint: { 'fill-color': tones.mapWater } },
    { id: 'building', type: 'fill', source: 'openmaptiles', 'source-layer': 'building', minzoom: 13,
      paint: { 'fill-color': tones.mapLand, 'fill-outline-color': tones.mapLandEdge } },
    { id: 'road-secondary', type: 'line', source: 'openmaptiles', 'source-layer': 'transportation',
      filter: ['in', 'class', 'secondary', 'tertiary'],
      paint: { 'line-color': tones.mapStreet, 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 0.6, 16, 3.5] } },
    { id: 'road-primary', type: 'line', source: 'openmaptiles', 'source-layer': 'transportation',
      filter: ['in', 'class', 'primary', 'trunk'],
      paint: { 'line-color': tones.mapRoad, 'line-width': ['interpolate', ['linear'], ['zoom'], 6, 0.8, 16, 5] } },
    { id: 'road-motorway', type: 'line', source: 'openmaptiles', 'source-layer': 'transportation',
      filter: ['==', 'class', 'motorway'],
      paint: { 'line-color': tones.mapHighway, 'line-width': ['interpolate', ['linear'], ['zoom'], 5, 1, 16, 6] } },
    { id: 'boundary', type: 'line', source: 'openmaptiles', 'source-layer': 'boundary',
      filter: ['<=', 'admin_level', 2], paint: { 'line-color': tones.mapBorder, 'line-width': 0.8, 'line-dasharray': [3, 2] } },
    { id: 'place-labels', type: 'symbol', source: 'openmaptiles', 'source-layer': 'place',
      filter: ['in', 'class', 'city', 'town'],
      layout: { 'text-field': '{name}', 'text-font': ['Noto Sans Regular'],
        'text-size': ['interpolate', ['linear'], ['zoom'], 6, 10, 12, 14] },
      paint: { 'text-color': tones.mapLabel, 'text-halo-color': tones.mapHalo, 'text-halo-width': 1.2 } },
    // Street names appear once the owner zooms in far enough to be choosing a
    // turn rather than reading a shape. Below z13 they are noise over the route.
    { id: 'road-labels', type: 'symbol', source: 'openmaptiles', 'source-layer': 'transportation_name',
      minzoom: 13,
      layout: { 'text-field': '{name}', 'text-font': ['Noto Sans Regular'], 'text-size': 11,
        'symbol-placement': 'line' },
      paint: { 'text-color': tones.mapLabelMinor, 'text-halo-color': tones.mapHalo, 'text-halo-width': 1.1 } },
  ],
}

/* ── Helpers ─────────────────────────────────────────────────────────────────── */

/** Can this renderer still hand out a WebGL2 context right now? */
export function webglAvailable(): boolean {
  try {
    const probe = document.createElement('canvas')
    const gl = probe.getContext('webgl2')
    // Hand the probe context straight back — holding it would consume one of the
    // very slots we are checking for.
    gl?.getExtension('WEBGL_lose_context')?.loseContext()
    return !!gl
  } catch {
    return false
  }
}

export function cssVar(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

function webMode(mode?: string): string {
  switch (mode) {
    case 'walk': return 'walking'
    case 'bicycle': return 'bicycling'
    case 'transit': return 'transit'
    default: return 'driving'
  }
}

function mapsDirUrl(nav: MapNavigate, via?: ViaStop[]): string {
  const stops = (via ?? []).map(asPoint).filter(Boolean) as LatLng[]
  return `https://www.google.com/maps/dir/?api=1&destination=${nav.lat},${nav.lng}&travelmode=${webMode(nav.mode)}`
    + (stops.length ? `&waypoints=${stops.map(p => `${p.lat},${p.lng}`).join('%7C')}` : '')
}

function openExternal(url: string): void {
  if (window.api?.openExternal) window.api.openExternal(url)
  else window.open(url, '_blank')
}

/** "1.4 km" / "600 m" — metres below a kilometre, where the turn actually is. */
function fmtDistance(metres?: number): string {
  if (metres == null) return ''
  return metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`
}

/** The point the footer describes: nav target → destination marker → centre → any marker. */
function focusPoint(spec: MapSpec): LatLng | undefined {
  return spec.navigate
    ?? spec.markers?.find(m => m.kind === 'destination')
    ?? spec.center
    ?? spec.markers?.[0]
}

/** Reverse-geocode via OpenStreetMap Nominatim (Electron has no CSP block).
 * Best-effort — returns null on any failure; short-address form. */
async function reverseGeocode(lat: number, lng: number): Promise<string | null> {
  try {
    const r = await fetch(
      `https://nominatim.openstreetmap.org/reverse?format=jsonv2&zoom=16&lat=${lat}&lon=${lng}`,
    )
    if (!r.ok) return null
    const a = (await r.json())?.address ?? {}
    const parts = [
      a.road ?? a.neighbourhood ?? a.suburb,
      a.city ?? a.town ?? a.village ?? a.county,
      a.state,
    ].filter(Boolean)
    return [...new Set(parts)].slice(0, 2).join(', ') || null
  } catch {
    return null
  }
}

/** Igor call with the session's key. Null on any failure — every caller here
 * degrades to "that part of the card is missing", never to a wrong drawing. */
export function useIgor(): (path: string) => Promise<any | null> {
  const { state } = useChatContext()
  const apiBase = state.config?.apiBase
  const apiKey = state.config?.apiKey
  return useCallback(async (path: string) => {
    if (!apiBase) return null
    try {
      const res = await fetch(`${apiBase}${path}`, {
        headers: apiKey ? { 'X-API-Key': apiKey } : {},
      })
      return res.ok ? await res.json() : null
    } catch {
      return null
    }
  }, [apiBase, apiKey])
}

/**
 * Fills in geometry, congestion and turn lists for routes that arrived as a
 * routeId. Returns null while a fetch is outstanding so the card renders once,
 * complete, rather than drawing a half-empty map and then jumping.
 *
 * A failed fetch yields a route with no polyline, which draws no line — the
 * honest outcome. Never fabricate geometry to fill the gap.
 */
function useResolvedRoutes(spec: MapSpec | null): MapSpec | null {
  const igor = useIgor()
  const [resolved, setResolved] = useState<MapSpec | null>(null)

  const pending = !!spec?.routes?.some(r => !r.polyline && r.routeId)

  useEffect(() => {
    if (!spec) { setResolved(null); return }
    if (!pending) { setResolved(spec); return }
    let alive = true
    ;(async () => {
      const routes = await Promise.all(
        (spec.routes ?? []).map(async r => {
          if (r.polyline || !r.routeId) return r
          const body = await igor(`/navigation/route/${r.routeId}`)
          if (!body) return r
          return {
            ...r,
            polyline: (body.polyline as string) || '',
            traffic: (body.traffic as TrafficBand[]) ?? [],
            steps: (body.steps as RouteStep[]) ?? [],
            // The fence's figures win — they are what the model told the owner
            // in prose, and a card disagreeing with the sentence above it is
            // worse than a card missing a field. The store only fills the gaps.
            label: r.label ?? (body.label as string | undefined),
            distanceKm: r.distanceKm ?? (body.distanceKm as number | undefined),
            durationMin: r.durationMin ?? (body.durationMin as number | undefined),
            noTrafficMin: r.noTrafficMin ?? (body.noTrafficMin as number | undefined),
            mode: r.mode ?? (body.mode as string | undefined),
            // Trip facts only the store knows — never taken from the fence.
            origin: asPoint(body.origin),
            destination: asPoint(body.destination),
            originLabel: body.originLabel as string | undefined,
            destLabel: body.destLabel as string | undefined,
            via: Array.isArray(body.via) ? (body.via as ViaStop[]) : undefined,
            warnings: Array.isArray(body.warnings) ? (body.warnings as string[]) : undefined,
            avoid: Array.isArray(body.avoid) ? (body.avoid as string[]) : undefined,
            departAt: body.departAt as string | undefined,
            arriveAt: body.arriveAt as string | undefined,
            leaveBy: body.leaveBy as string | undefined,
            arriveBy: body.arriveBy as string | undefined,
            googleMapsUrl: body.googleMapsUrl as string | undefined,
          }
        }),
      )
      if (alive) setResolved({ ...spec, routes })
    })()
    return () => { alive = false }
  }, [spec, pending, igor])

  return resolved
}

/**
 * Resolves a placesId into the full result set.
 *
 * Undefined = nothing to fetch; null = fetch failed or is still running. A
 * failure leaves the card with its routes and markers and no place list, which
 * is exactly what it looked like before places existed — never a set of pins
 * with invented names.
 */
function usePlaces(placesId?: string): {
  places: MapPlace[] | null | undefined; center?: LatLng; centerKind?: string
} {
  const igor = useIgor()
  const [places, setPlaces] = useState<MapPlace[] | null | undefined>(placesId ? null : undefined)
  const [center, setCenter] = useState<LatLng | undefined>(undefined)
  const [centerKind, setCenterKind] = useState<string | undefined>(undefined)

  useEffect(() => {
    if (!placesId) { setPlaces(undefined); setCenter(undefined); setCenterKind(undefined); return }
    let alive = true
    setPlaces(null)
    ;(async () => {
      const body = await igor(`/navigation/places/${placesId}`)
      if (!alive) return
      const list = body?.places
      // A record without a real point cannot be a pin; drop it rather than let
      // it reach the map code.
      setPlaces(Array.isArray(list)
        ? (list as MapPlace[]).filter(p => p && typeof p.name === 'string' && asPoint(p))
        : null)
      setCenter(asPoint(body?.center))
      setCenterKind(typeof body?.centerKind === 'string' ? body.centerKind : undefined)
    })()
    return () => { alive = false }
  }, [placesId, igor])

  return { places, center, centerKind }
}

/**
 * The search centre as a marker, saying what it is. "Near me" means the owner
 * must see where "me" is — a ring of pins with no reference point answers
 * nothing. Only a centre the server recorded as the owner's live position is
 * drawn as YOU ARE HERE; a home fallback says HOME, anything else stays a
 * neutral search centre, so the card never claims a position it doesn't know.
 */
function centreMarker(center: LatLng, kind?: string): MapMarker {
  if (kind === 'live') return { ...center, kind: 'you', label: 'YOU ARE HERE' }
  if (kind === 'home') return { ...center, kind: 'origin', label: 'HOME' }
  if (kind === 'route') return { ...center, kind: 'origin', label: 'START' }
  return { ...center, kind: 'origin', label: 'SEARCH CENTRE' }
}

/* ── Component ───────────────────────────────────────────────────────────────── */

export default function MapBlock({ children }: { children: string }): React.ReactElement {
  const parsed = useMemo<MapSpec | null>(() => {
    try {
      const s = sanitizeSpec(JSON.parse(repairFence(wrapBareMembers(children))))
      if (!s) return null
      const hasContent =
        (s.markers?.length ?? 0) > 0 || (s.routes?.length ?? 0) > 0 || !!s.center || !!s.places
      return hasContent ? s : null
    } catch {
      return null
    }
  }, [children])

  const resolved = useResolvedRoutes(parsed)
  const { places, center: searchCenter, centerKind } = usePlaces(parsed?.places)
  // The stored trip's endpoints, and the search centre of a places card, as
  // markers — unless the fence already placed its own.
  const spec = useMemo<MapSpec | null>(() => {
    if (!resolved) return null
    const markers = endpointMarkers(resolved)
    if (searchCenter && !markers.some(m => m.kind === 'origin' || m.kind === 'you')) {
      markers.push(centreMarker(searchCenter, centerKind))
    }
    return { ...resolved, markers }
  }, [resolved, searchCenter, centerKind])

  // Which route the card is currently about. Starts on the model's pick and
  // then belongs to the owner — every readout, the drawn line, the turn list
  // and NAVIGATE all follow this one number.
  const routes = spec?.routes ?? []
  const initial = Math.max(0, routes.findIndex(r => r.primary))
  const [selected, setSelected] = useState(0)
  useEffect(() => { setSelected(initial) }, [initial, spec])

  const [openPlace, setOpenPlace] = useState<number | null>(null)
  useEffect(() => { setOpenPlace(null) }, [places])

  const [expanded, setExpanded] = useState(false)
  const [showSteps, setShowSteps] = useState(false)

  if (!parsed) return looksIncomplete(children) ? <Materializing /> : <ParseError raw={children} />
  if (!spec) return <Materializing />   // fetching route geometry

  const active = routes[selected] ?? routes[0]
  const place = places && openPlace != null ? places[openPlace] : undefined
  const focus = focusPoint(spec)

  // NAVIGATE targets whatever the card is currently about: an opened place
  // first, then the fence's own target, then a destination marker. An ORIGIN
  // marker is never a fallback — a places card carries one for "you are here",
  // and offering to navigate the owner to where they already stand is worse
  // than offering nothing.
  const activeDest = asPoint(active?.destination)
  const navTarget: MapNavigate | undefined = place
    ? { lat: place.lat, lng: place.lng, mode: place.travelMode ?? active?.mode, label: place.name }
    : spec.navigate
      ?? (activeDest && { ...activeDest, mode: active?.mode, label: active?.destLabel })
      ?? (spec.markers?.find(m => m.kind === 'destination') as MapNavigate | undefined)
      ?? (spec.markers?.find(m => m.kind !== 'origin' && m.kind !== 'you') as MapNavigate | undefined)

  return (
    <MapPanel title={spec.title} route={active} placeCount={places?.length}>
      {routes.length > 1 && (
        <RouteTabs routes={routes} selected={selected} onSelect={setSelected} />
      )}

      <MapCanvas
        spec={spec}
        places={places ?? undefined}
        selectedRoute={selected}
        openPlace={openPlace}
        onPlaceClick={setOpenPlace}
        expanded={expanded}
        onToggleExpand={() => setExpanded(v => !v)}
      />

      {active?.traffic?.length ? <TrafficBar route={active} /> : null}

      {active ? <TripFacts route={active} /> : null}

      {place
        ? <PlaceDetail place={place} onClose={() => setOpenPlace(null)} />
        : asPoint(focus) && <CoordinateFooter lat={asPoint(focus)!.lat} lng={asPoint(focus)!.lng} />}

      {places && places.length > 0 && (
        <PlaceList places={places} open={openPlace} onSelect={setOpenPlace} />
      )}

      {active?.steps?.length ? <TransitStrip steps={active.steps} /> : null}

      {active?.steps?.length ? (
        <StepList
          steps={active.steps}
          open={showSteps}
          onToggle={() => setShowSteps(v => !v)}
        />
      ) : null}

      <MapActions target={navTarget} place={place} via={place ? undefined : active?.via} />
    </MapPanel>
  )
}

/* ── Header + route switcher ─────────────────────────────────────────────────── */

function MapPanel({ title, route, placeCount, children }: {
  title?: string; route?: MapRoute; placeCount?: number; children: React.ReactNode
}): React.ReactElement {
  const idx = title ? title.indexOf('_') : -1
  const main = idx > -1 ? title!.slice(0, idx) : title
  const sub = idx > -1 ? title!.slice(idx) : ''
  const readout = route
    ? [route.distanceKm != null ? `${route.distanceKm} KM` : '', route.durationMin != null ? `${route.durationMin} MIN` : '']
        .filter(Boolean).join(' · ')
    : placeCount != null ? `${placeCount} FOUND` : ''

  return (
    <div className="hb-glass-sm hb-widget" style={{
      position: 'relative', background: fade(tones.mapPanel, 0.6),
      backdropFilter: 'var(--hb-holo-blur)', WebkitBackdropFilter: 'var(--hb-holo-blur)',
      border: '1px solid var(--hb-edge)', boxShadow: 'var(--hb-holo-shadow)',
      margin: '0.75rem 0', overflow: 'hidden', animation: 'widgetEntrance 0.35s ease both',
    }}>
      {(title || readout) && (
        <div style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          height: 28, padding: '0 0.75rem', background: 'rgba(var(--hb-accent-rgb),0.1)',
          boxShadow: `inset 0 1px 0 0 ${white(0.14)}`,
          borderBottom: '1px solid rgba(var(--hb-accent-rgb),0.22)',
          fontFamily: 'var(--font-ui)', fontSize: '0.82rem', fontWeight: 700,
          letterSpacing: '0.2em', textTransform: 'uppercase', userSelect: 'none',
        }}>
          <span><span style={{ color: tones.white }}>{main}</span>{sub && <span style={{ color: 'var(--hb-cyan)' }}>{sub}</span>}</span>
          {readout && <span style={{ color: 'var(--hb-cyan-bright)', fontSize: '0.72rem', letterSpacing: '0.1em' }}>{readout}</span>}
        </div>
      )}
      <div style={{ padding: '0.6rem 0' }}>{children}</div>
    </div>
  )
}

/**
 * The route switcher. Every option get_route returned, side by side with the
 * one number that decides between them (ETA) and the one that explains it
 * (delay vs free-flow). Picking one re-draws the map and re-points NAVIGATE —
 * comparing routes was the whole reason to ask for alternatives, and a card
 * that only ever showed the winner threw that away.
 */
function RouteTabs({ routes, selected, onSelect }: {
  routes: MapRoute[]; selected: number; onSelect: (i: number) => void
}): React.ReactElement {
  const fastest = routes.reduce(
    (best, r, i) => (r.durationMin != null && (routes[best].durationMin == null || r.durationMin < routes[best].durationMin!) ? i : best),
    0,
  )
  return (
    <div style={{
      display: 'flex', gap: 6, padding: '0 0.75rem 0.6rem',
      overflowX: 'auto', scrollbarWidth: 'thin',
    }}>
      {routes.map((r, i) => {
        const on = i === selected
        const delay = r.durationMin != null && r.noTrafficMin != null
          ? r.durationMin - r.noTrafficMin : null
        const heavy = delay != null && r.noTrafficMin! > 0 && delay / r.noTrafficMin! > 0.25
        return (
          <button
            key={r.routeId ?? i}
            onClick={() => onSelect(i)}
            title={r.label || undefined}
            style={{
              flex: '1 1 0', minWidth: 108, textAlign: 'left', cursor: 'pointer',
              padding: '0.4rem 0.55rem', borderRadius: 'var(--r-xs)',
              background: on ? 'rgba(var(--hb-accent-rgb),0.16)' : white(0.03),
              border: `1px solid rgba(var(--hb-accent-rgb),${on ? 0.5 : 0.16})`,
              fontFamily: 'var(--font-ui)', lineHeight: 1.25,
            }}
          >
            <div style={{
              display: 'flex', alignItems: 'baseline', gap: 5,
              color: on ? 'var(--hb-cyan-bright)' : 'var(--hb-text-dim)',
            }}>
              <span style={{ fontSize: '0.92rem', fontWeight: 700 }}>
                {r.durationMin != null ? r.durationMin : '?'}
              </span>
              <span style={{ fontSize: '0.8125rem', letterSpacing: '0.12em' }}>MIN</span>
              {i === fastest && routes.length > 1 && (
                <span style={{ fontSize: '0.78rem', letterSpacing: '0.1em', color: TRAFFIC_COLORS.NORMAL }}>
                  FASTEST
                </span>
              )}
            </div>
            <div style={{
              fontSize: '0.8125rem', letterSpacing: '0.06em', color: 'var(--hb-text-faint)',
              whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
            }}>
              {[r.distanceKm != null ? `${r.distanceKm} km` : '', r.label || '']
                .filter(Boolean).join(' · ') || 'ROUTE'}
            </div>
            {delay != null && delay > 0 && (
              <div style={{
                fontSize: '0.78rem', letterSpacing: '0.08em',
                color: heavy ? 'var(--hb-amber)' : 'var(--hb-text-faint)',
              }}>+{delay} MIN TRAFFIC</div>
            )}
          </button>
        )
      })}
    </div>
  )
}

/* ── The map surface ─────────────────────────────────────────────────────────── */

function MapCanvas({ spec, places, selectedRoute, openPlace, onPlaceClick, expanded, onToggleExpand }: {
  spec: MapSpec
  places?: MapPlace[]
  selectedRoute: number
  openPlace: number | null
  onPlaceClick: (i: number | null) => void
  expanded: boolean
  onToggleExpand: () => void
}): React.ReactElement {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const placeMarkers = useRef<maplibregl.Marker[]>([])
  const [failed, setFailed] = useState<string | null>(null)
  // Bumped once the route layers exist, so the selection effect repaints them.
  const [layersTick, setLayersTick] = useState(0)
  const [tilesDown, setTilesDown] = useState(false)
  const height = expanded ? 460 : (spec.height ?? 240)

  // Latest click handler without rebuilding the map: markers are created once,
  // and a marker holding a stale closure would open the wrong record after any
  // re-render.
  const clickRef = useRef(onPlaceClick)
  clickRef.current = onPlaceClick

  /* Build once per spec/places: sources, layers, markers, camera. */
  useEffect(() => {
    if (!containerRef.current) return
    const accent = cssVar('--hb-cyan', tones.cyan)
    const accentBright = cssVar('--hb-cyan-bright', tones.ice)
    const dim = cssVar('--hb-cyan-dim', tones.mapRouteDim)

    // MapLibre needs a WebGL2 context and browsers cap how many can be live at
    // once; past the cap, construction throws. Probe first, so a chat full of
    // maps degrades to a readable message instead of an exception.
    // (maplibregl.supported() existed in v3 and was removed in v4 — hence the
    // hand-rolled check.)
    if (!webglAvailable()) {
      setFailed('WebGL unavailable — too many live maps, or no GPU acceleration.')
      return
    }

    // Everything the camera must frame, known BEFORE the map exists. The camera
    // used to be fitted inside the 'load' event — which waits for the basemap
    // tiles. When the tile server was slow or unreachable, 'load' never came:
    // the map sat at [0,0] in the ocean with no pins, a black box with zoom
    // buttons. Framing at construction and placing markers straight away (they
    // are DOM overlays and need no style) keeps the card useful with no tiles.
    const geometry = (spec.routes ?? []).map(r => decodePolyline(r.polyline ?? ''))
    const bounds = new maplibregl.LngLatBounds()
    let hasBounds = false
    const extend = (lng: number, lat: number) => {
      if (Number.isFinite(lng) && Number.isFinite(lat)) { bounds.extend([lng, lat]); hasBounds = true }
    }
    geometry.forEach(coords => { if (coords.length >= 2) coords.forEach(c => extend(c[0], c[1])) })
    ;(spec.markers ?? []).forEach(m => extend(m.lng, m.lat))
    ;(places ?? []).forEach(p => extend(p.lng, p.lat))

    let map: maplibregl.Map
    try {
      const camera = spec.center
        ? { center: [spec.center.lng, spec.center.lat] as [number, number], zoom: spec.zoom ?? 12 }
        : hasBounds
          ? { bounds, fitBoundsOptions: { padding: 44, maxZoom: 15 } }
          : { center: [0, 0] as [number, number], zoom: 1 }
      map = new maplibregl.Map({
        container: containerRef.current,
        style: STARK_STYLE,
        interactive: true, // zoom / pan / rotate
        attributionControl: { compact: true },
        ...camera,
      })
    } catch (e) {
      setFailed(e instanceof Error ? e.message : String(e))
      return
    }
    mapRef.current = map
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')

    // Say so when the basemap never arrives, instead of leaving a silent black
    // box: the pins, the line and every readout below still work without it.
    let loaded = false
    const tileTimer = setTimeout(() => { if (!loaded) setTilesDown(true) }, 15000)
    map.on('error', e => console.warn('[MapBlock] map error', e?.error ?? e))

    try {
      // Fence + trip markers — coloured HTML dots by kind.
      ;(spec.markers ?? []).forEach(m => {
        if (m.kind === 'you') { youMarker(m).addTo(map); return }
        const color = m.kind === 'origin' ? accentBright
          : m.kind === 'destination' ? accent
          : m.kind === 'stop' ? TRAFFIC_COLORS.SLOW : dim
        const size = m.kind === 'destination' ? 16 : m.kind === 'origin' ? 14 : m.kind === 'stop' ? 12 : 10
        const el = document.createElement('div')
        el.style.cssText =
          `width:${size}px;height:${size}px;border-radius:50%;background:${color};` +
          `border:1.6px solid ${white(0.85)};box-shadow:0 0 8px ` + color
        if (m.label) el.title = m.label
        const marker = new maplibregl.Marker({ element: el }).setLngLat([m.lng, m.lat])
        if (m.label || m.subtitle) {
          const popup = document.createElement('div')
          const title = document.createElement('strong')
          title.textContent = m.label ?? ''
          popup.appendChild(title)
          if (m.subtitle) { popup.appendChild(document.createElement('br')); popup.appendChild(document.createTextNode(m.subtitle)) }
          marker.setPopup(new maplibregl.Popup({ offset: 12, closeButton: false })
            .setDOMContent(popup))
        }
        marker.addTo(map)
      })

      // Place markers — numbered to match the list below, and clickable, which
      // is the whole difference between "dots on a map" and a card the owner
      // can shop from.
      //
      // Two elements, not one: MapLibre owns the outer element's `transform`
      // and rewrites it on every camera frame, so any highlight scale written
      // there is erased the moment the map moves. The pin lives in a child the
      // library never touches.
      placeMarkers.current = (places ?? []).map((p, i) => {
        const wrap = document.createElement('div')
        const pin = document.createElement('div')
        pin.style.cssText =
          'width:22px;height:22px;border-radius:50%;cursor:pointer;' +
          'display:flex;align-items:center;justify-content:center;' +
          'font-family:var(--font-ui);font-size:11px;font-weight:700;' +
          `color:${tones.inkTeal};background:${accent};` +
          `border:1.6px solid ${white(0.85)};transition:transform .12s ease`
        pin.textContent = String(i + 1)
        pin.title = p.name
        pin.addEventListener('click', ev => {
          ev.stopPropagation()          // the map's own click clears the selection
          clickRef.current(i)
        })
        wrap.appendChild(pin)
        return new maplibregl.Marker({ element: wrap }).setLngLat([p.lng, p.lat]).addTo(map)
      })
    } catch (e) {
      console.error('[MapBlock] failed to place markers', e)
    }

    // Tapping empty map closes the open record — the gesture everyone expects
    // from a bottom sheet.
    map.on('click', () => clickRef.current(null))

    // Route lines need the style's sources, so they wait for it. Everything
    // below runs inside MapLibre's own async event dispatch, OUTSIDE React's
    // call stack — a throw here is NOT caught by the ErrorBoundary and becomes
    // an unhandled window error. Contain it here or not at all.
    map.on('load', () => {
      loaded = true
      setTilesDown(false)
      try {
      // Routes. Every route gets its full layer stack up front and selection
      // only flips opacity — a switcher that tore down and rebuilt sources on
      // every tap would flicker and re-fit the camera under the owner's hand.
      //
      // Laid down in passes rather than route by route, and that ordering is
      // the point: MapLibre draws in insertion order, so if route 0's layers all
      // went down before route 1's, selecting route 0 would leave it drawn
      // UNDERNEATH route 1's line wherever the two share a road. Every dim line
      // first, then every glow, then every bright line, then every congestion
      // overlay — so whichever route is selected is on top by construction.
      geometry.forEach((coords, i) => {
        if (coords.length < 2) return
        map.addSource(`route-${i}`, {
          type: 'geojson',
          data: { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords } },
        })
        map.addLayer({ id: `route-dim-${i}`, type: 'line', source: `route-${i}`,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': dim, 'line-opacity': 0.65, 'line-width': 2.5 } })
      })

      geometry.forEach((coords, i) => {
        if (coords.length < 2) return
        map.addLayer({ id: `route-glow-${i}`, type: 'line', source: `route-${i}`,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': accent, 'line-opacity': 0, 'line-width': 12 } })
      })

      geometry.forEach((coords, i) => {
        if (coords.length < 2) return
        // With congestion data this becomes the casing under the coloured
        // bands; without it, it IS the route and carries the accent.
        const hasTraffic = !!spec.routes?.[i].traffic?.length
        map.addLayer({ id: `route-line-${i}`, type: 'line', source: `route-${i}`,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: {
            'line-color': hasTraffic ? tones.mapRouteCase : accentBright,
            'line-opacity': 0,
            'line-width': hasTraffic ? 7 : 4.5,
          } })
      })

      geometry.forEach((coords, i) => {
        const bands = trafficFeatures(coords, spec.routes?.[i].traffic ?? [])
        if (!bands.length) return
        map.addSource(`traffic-${i}`, {
          type: 'geojson', data: { type: 'FeatureCollection', features: bands },
        })
        map.addLayer({ id: `traffic-line-${i}`, type: 'line', source: `traffic-${i}`,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: {
            'line-color': ['match', ['get', 'speed'],
              'NORMAL', TRAFFIC_COLORS.NORMAL,
              'SLOW', TRAFFIC_COLORS.SLOW,
              'TRAFFIC_JAM', TRAFFIC_COLORS.TRAFFIC_JAM,
              accentBright],
            'line-width': 5, 'line-opacity': 0,
          } })
      })
      // Paint the current selection now that the layers exist.
      setLayersTick(t => t + 1)
      } catch (e) {
        console.error('[MapBlock] failed to draw route layers', e)
        setFailed(e instanceof Error ? e.message : String(e))
      }
    })

    // Release the WebGL context on unmount. Browsers cap concurrent contexts, so
    // leaking one per map would eventually make every later map fail to build.
    return () => {
      clearTimeout(tileTimer)
      placeMarkers.current = []
      mapRef.current = null
      try { map.remove() } catch { /* already gone */ }
    }
  }, [spec, places])

  /* Selection → paint. Cheap enough to run on every tap; no source churn. */
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const apply = () => {
      ;(spec.routes ?? []).forEach((_route, i) => {
        if (!map.getLayer(`route-line-${i}`)) return
        const on = i === selectedRoute
        map.setPaintProperty(`route-dim-${i}`, 'line-opacity', on ? 0 : 0.65)
        map.setPaintProperty(`route-glow-${i}`, 'line-opacity', on ? 0.26 : 0)
        map.setPaintProperty(`route-line-${i}`, 'line-opacity', on ? 1 : 0)
        if (map.getLayer(`traffic-line-${i}`)) {
          map.setPaintProperty(`traffic-line-${i}`, 'line-opacity', on ? 1 : 0)
        }
      })
    }
    apply()
  }, [spec, selectedRoute, layersTick])

  /* Opened place → fly to it and lift its marker. */
  useEffect(() => {
    placeMarkers.current.forEach((marker, i) => {
      const pin = marker.getElement().firstElementChild as HTMLElement | null
      if (!pin) return
      const on = i === openPlace
      pin.style.transform = on ? 'scale(1.35)' : 'scale(1)'
      pin.style.boxShadow = on ? '0 0 14px rgba(var(--hb-accent-rgb),0.9)' : 'none'
      marker.getElement().style.zIndex = on ? '3' : '1'
    })
    const map = mapRef.current
    if (map && openPlace != null && placeMarkers.current[openPlace]) {
      map.easeTo({ center: placeMarkers.current[openPlace].getLngLat(), duration: 420 })
    }
  }, [openPlace])

  /* The container resized under a live canvas — MapLibre only notices if told. */
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const t = setTimeout(() => { try { map.resize() } catch { /* gone */ } }, 60)
    return () => clearTimeout(t)
  }, [expanded])

  return (
    <div style={{ position: 'relative', height, margin: '0 0.25rem', transition: 'height 0.2s ease' }}>
      {/* Ground behind the map, so a dead tile server still reads as design.
          This was a 28px wireframe GRID — a banned prop, and the one piece of
          set dressing the map still carried. The deck draws the same idea as a
          flat dark ground, which the canvas covers anyway when it loads. */}
      <div style={{
        position: 'absolute', inset: 0, pointerEvents: 'none',
        background: 'linear-gradient(160deg, var(--hb-petrol), var(--hb-void))',
      }} />
      <div ref={containerRef} style={{ position: 'absolute', inset: 0, borderRadius: 'var(--r-xs)', overflow: 'hidden' }} />
      {!failed && (
        <button
          onClick={onToggleExpand}
          title={expanded ? 'Collapse map' : 'Expand map'}
          className="glass-round"
          style={{
            position: 'absolute', left: 20, top: 20, zIndex: 2, cursor: 'pointer',
            display: 'flex', alignItems: 'center', gap: 8, height: 34, padding: '0 14px',
            background: `linear-gradient(160deg, ${white(0.08)}, ${white(0.02)})`,
            border: `1px solid ${white(0.12)}`,
            backdropFilter: 'blur(var(--blur-7))', WebkitBackdropFilter: 'blur(var(--blur-7))',
            color: 'var(--hb-text)', fontSize: '0.845rem',
          }}
        >{expanded ? 'Shrink' : 'Expand'}</button>
      )}
      {!failed && tilesDown && (
        <div style={{
          position: 'absolute', left: 0, right: 0, bottom: 10, zIndex: 2, textAlign: 'center',
          pointerEvents: 'none', fontFamily: 'var(--font-ui)', fontSize: '0.8125rem',
          letterSpacing: '0.1em', color: 'var(--hb-text-faint)',
        }}>BASEMAP OFFLINE — PINS AND ROUTE STILL LIVE</div>
      )}
      {failed && (
        // The wireframe behind still reads as design, so this stays a quiet
        // caption rather than a full error panel — the route figures below
        // (distance, duration, NAVIGATE) remain usable without the canvas.
        <div style={{
          position: 'absolute', inset: 0, display: 'flex',
          alignItems: 'center', justifyContent: 'center', textAlign: 'center',
          padding: '0 1rem', fontFamily: 'var(--font-ui)',
          fontSize: '0.875rem', letterSpacing: '0.1em', color: 'var(--hb-text-faint)',
        }}>
          Map canvas unavailable<br />{failed.slice(0, 90)}
        </div>
      )}
    </div>
  )
}

/* ── Readouts ────────────────────────────────────────────────────────────────── */

/**
 * The congestion bar: the same green/amber/red as the line, as one proportional
 * strip. It answers "how bad, and is it bad the whole way or in one place" at a
 * glance — which the +N MIN number alone never could.
 */
function TrafficBar({ route }: { route: MapRoute }): React.ReactElement | null {
  const bands = route.traffic ?? []
  const spans: Record<string, number> = { NORMAL: 0, SLOW: 0, TRAFFIC_JAM: 0 }
  bands.forEach(b => { spans[b.speed] = (spans[b.speed] ?? 0) + Math.max(b.end - b.start, 0) })
  const total = spans.NORMAL + spans.SLOW + spans.TRAFFIC_JAM
  if (!total) return null

  const delay = route.durationMin != null && route.noTrafficMin != null
    ? route.durationMin - route.noTrafficMin : null
  const heavy = delay != null && route.noTrafficMin! > 0 && delay / route.noTrafficMin! > 0.25

  return (
    <div style={{ padding: '0.5rem 0.75rem 0', fontFamily: 'var(--font-ui)' }}>
      <div style={{ display: 'flex', height: 5, borderRadius: 'var(--r-xs)', overflow: 'hidden', gap: 1 }}>
        {(['NORMAL', 'SLOW', 'TRAFFIC_JAM'] as const).map(s => spans[s] > 0 && (
          <div key={s} style={{ flex: spans[s], background: TRAFFIC_COLORS[s] }} title={TRAFFIC_WORDS[s]} />
        ))}
      </div>
      <div style={{
        display: 'flex', gap: 10, marginTop: 5, flexWrap: 'wrap',
        fontSize: '0.8125rem', letterSpacing: '0.1em', color: 'var(--hb-text-faint)',
      }}>
        {(['NORMAL', 'SLOW', 'TRAFFIC_JAM'] as const).map(s => spans[s] > 0 && (
          <span key={s} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span style={{ width: 7, height: 7, borderRadius: 'var(--r-xs)', background: TRAFFIC_COLORS[s] }} />
            {Math.round((100 * spans[s]) / total)}% {TRAFFIC_WORDS[s]}
          </span>
        ))}
        {delay != null && delay > 0 && (
          <span style={{ color: heavy ? 'var(--hb-amber)' : 'var(--hb-text-dim)' }}>
            +{delay} MIN VS FREE-FLOW
          </span>
        )}
      </div>
    </div>
  )
}

/**
 * What the owner needs about the trip that isn't distance or time: when to
 * leave for a deadline, when they'll get there, what Google warns about
 * (tolls), and what was avoided on request. Absent facts draw nothing.
 */
function TripFacts({ route }: { route: MapRoute }): React.ReactElement | null {
  const chips: React.ReactNode[] = []
  if (route.leaveBy) {
    chips.push(<span key="lb" style={{ color: 'var(--hb-cyan-bright)', fontWeight: 700 }}>
      LEAVE BY {route.leaveBy}{route.arriveBy ? ` · DUE ${route.arriveBy}` : ''}
    </span>)
  } else if (route.departAt && route.arriveAt) {
    chips.push(<span key="t" style={{ color: 'var(--hb-cyan-bright)' }}>
      {route.departAt} → {route.arriveAt}
    </span>)
  }
  if (route.leaveBy && route.arriveAt) {
    chips.push(<span key="eta">ARRIVE {route.arriveAt}</span>)
  }
  ;(route.avoid ?? []).forEach(a => chips.push(<span key={`a-${a}`}>NO {a.toUpperCase()}</span>))
  ;(route.via ?? []).forEach((v, i) => chips.push(
    <span key={`v-${i}`} style={{ color: TRAFFIC_COLORS.SLOW }}>VIA {(v.label ?? `STOP ${i + 1}`).toUpperCase()}</span>,
  ))
  const warnings = route.warnings ?? []
  if (!chips.length && !warnings.length) return null
  return (
    <div style={{ padding: '0.5rem 0.75rem 0', fontFamily: 'var(--font-ui)' }}>
      {chips.length > 0 && (
        <div style={{
          display: 'flex', gap: 10, flexWrap: 'wrap',
          fontSize: '0.8125rem', letterSpacing: '0.1em', color: 'var(--hb-text-dim)',
        }}>{chips}</div>
      )}
      {warnings.map((w, i) => (
        <div key={i} style={{ marginTop: 3, fontSize: '0.845rem', color: 'var(--hb-amber)' }}>⚠ {w}</div>
      ))}
    </div>
  )
}

function CoordinateFooter({ lat, lng }: { lat: number; lng: number }): React.ReactElement {
  const [address, setAddress] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    reverseGeocode(lat, lng).then(a => { if (alive) setAddress(a) })
    return () => { alive = false }
  }, [lat, lng])
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 8,
      padding: '0.5rem 0.75rem 0', fontFamily: 'var(--font-ui)',
    }}>
      <span style={{ color: 'var(--hb-cyan-bright)', fontSize: '0.8rem' }}>◎</span>
      <div style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.35 }}>
        <span style={{ color: 'var(--hb-cyan-bright)', fontSize: '0.72rem', letterSpacing: '0.06em' }}>
          {lat.toFixed(5)}, {lng.toFixed(5)}
        </span>
        {address && (
          <span style={{ color: 'var(--hb-text-dim)', fontSize: '0.875rem' }}>{address}</span>
        )}
      </div>
    </div>
  )
}

/* ── Places ──────────────────────────────────────────────────────────────────── */

/** Rating, open state, price, distance — the line that decides between two
 * otherwise identical results. */
function placeMeta(p: MapPlace): React.ReactElement {
  const bits: React.ReactNode[] = []
  const rating = Number(p.rating)
  if (p.rating != null && Number.isFinite(rating)) {
    bits.push(<span key="r" style={{ color: 'var(--hb-cyan-bright)' }}>
      {rating.toFixed(1)}★{p.reviews ? ` (${p.reviews})` : ''}
    </span>)
  }
  if (p.openNow != null) {
    bits.push(<span key="o" style={{ color: p.openNow ? TRAFFIC_COLORS.NORMAL : 'var(--hb-amber)' }}>
      {p.openNow ? 'OPEN' : 'CLOSED'}
    </span>)
  }
  // Road truth first: the detour a stop adds, else the real trip time, else
  // the straight-line distance older result sets carry.
  if (p.detourMin != null) {
    bits.push(<span key="d" style={{ color: 'var(--hb-text-dim)' }}>+{p.detourMin} MIN DETOUR</span>)
  } else if (p.travelMin != null) {
    const word = { walk: 'WALK', drive: 'DRIVE', bicycle: 'CYCLE', two_wheeler: 'RIDE' }[p.travelMode ?? ''] ?? ''
    bits.push(<span key="d" style={{ color: 'var(--hb-text-dim)' }}>
      {p.travelMin} MIN {word}{p.travelKm != null ? ` · ${p.travelKm} km` : ''}
    </span>)
  } else if (p.distanceKm != null) {
    bits.push(<span key="d">{p.distanceKm} km</span>)
  }
  if (p.cashOnly) bits.push(<span key="c" style={{ color: 'var(--hb-amber)' }}>CASH ONLY</span>)
  if (p.wheelchair) bits.push(<span key="w" title="Wheelchair-accessible entrance">♿</span>)
  if (p.priceLevel) bits.push(<span key="p">{p.priceLevel}</span>)
  if (p.status) bits.push(<span key="s" style={{ color: 'var(--hb-amber)' }}>{p.status.replace(/_/g, ' ').toLowerCase()}</span>)
  return (
    <span style={{ display: 'inline-flex', gap: 8, flexWrap: 'wrap', fontSize: '0.8125rem', letterSpacing: '0.06em', color: 'var(--hb-text-faint)' }}>
      {bits}
    </span>
  )
}

/**
 * The result list. Numbered to match the map pins, so "the third one" means the
 * same thing in the chat, on the list and on the map. Clicking a row is the same
 * gesture as clicking its pin.
 */
function PlaceList({ places, open, onSelect }: {
  places: MapPlace[]; open: number | null; onSelect: (i: number | null) => void
}): React.ReactElement {
  return (
    <div style={{
      margin: '0.55rem 0.5rem 0', maxHeight: 190, overflowY: 'auto',
      fontFamily: 'var(--font-ui)', scrollbarWidth: 'thin',
    }}>
      {places.map((p, i) => {
        const on = i === open
        return (
          <button
            key={p.placeId ?? `${p.lat},${p.lng},${i}`}
            onClick={() => onSelect(on ? null : i)}
            style={{
              display: 'flex', alignItems: 'flex-start', gap: 8, width: '100%',
              textAlign: 'left', cursor: 'pointer', padding: '0.4rem 0.5rem',
              background: on ? 'rgba(var(--hb-accent-rgb),0.14)' : 'transparent',
              border: 'none', borderLeft: `2px solid ${on ? 'var(--hb-cyan-bright)' : 'transparent'}`,
              borderRadius: 'var(--r-xs)',
            }}
          >
            <span style={{
              flex: '0 0 auto', width: 17, height: 17, borderRadius: 'var(--r-pill)',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              background: on ? 'var(--hb-cyan-bright)' : 'rgba(var(--hb-accent-rgb),0.28)',
              color: on ? tones.inkTeal : 'var(--hb-cyan-bright)',
              fontSize: '0.78rem', fontWeight: 700, marginTop: 1,
            }}>{i + 1}</span>
            <span style={{ minWidth: 0, lineHeight: 1.3 }}>
              <span style={{
                display: 'block', fontSize: '0.78rem', color: on ? tones.white : 'var(--hb-text-dim)',
                whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              }}>{p.name}</span>
              {placeMeta(p)}
            </span>
          </button>
        )
      })}
    </div>
  )
}

/** The opened record: everything the owner needs before deciding to go, and the
 * actions to act on it — call, open the site, navigate there. */
function PlaceDetail({ place, onClose }: { place: MapPlace; onClose: () => void }): React.ReactElement {
  const [hoursOpen, setHoursOpen] = useState(false)
  return (
    <div style={{
      margin: '0.55rem 0.5rem 0', padding: '0.55rem 0.65rem', borderRadius: 'var(--r-xs)',
      background: 'rgba(var(--hb-accent-rgb),0.09)',
      border: '1px solid rgba(var(--hb-accent-rgb),0.28)',
      fontFamily: 'var(--font-ui)',
    }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
        <div style={{ flex: 1, minWidth: 0, lineHeight: 1.35 }}>
          <div style={{ color: tones.white, fontSize: '0.92rem', fontWeight: 700 }}>{place.name}</div>
          {place.category && (
            <div style={{ fontSize: '0.8125rem', letterSpacing: '0.1em', color: 'var(--hb-cyan)', textTransform: 'uppercase' }}>
              {place.category}
            </div>
          )}
          <div style={{ marginTop: 2 }}>{placeMeta(place)}</div>
          {place.address && (
            <div style={{ marginTop: 3, fontSize: '0.875rem', color: 'var(--hb-text-dim)' }}>{place.address}</div>
          )}
          {place.summary && (
            <div style={{ marginTop: 3, fontSize: '0.875rem', color: 'var(--hb-text-faint)' }}>{place.summary}</div>
          )}
        </div>
        <button onClick={onClose} title="Close" style={{
          cursor: 'pointer', background: 'transparent', border: 'none',
          color: 'var(--hb-text-faint)', fontSize: '0.85rem', lineHeight: 1, padding: 2,
        }}>✕</button>
      </div>

      {place.hours && place.hours.length > 0 && (
        <div style={{ marginTop: 5 }}>
          <button onClick={() => setHoursOpen(v => !v)} style={{
            cursor: 'pointer', background: 'transparent', border: 'none', padding: 0,
            color: 'var(--hb-cyan)', fontFamily: 'var(--font-ui)',
            fontSize: '0.8125rem', letterSpacing: '0.12em', fontWeight: 700,
          }}>{hoursOpen ? '▾ HOURS' : '▸ HOURS'}</button>
          {hoursOpen && (
            <div style={{ marginTop: 3, fontSize: '0.845rem', color: 'var(--hb-text-dim)', lineHeight: 1.5 }}>
              {place.hours.map((h, i) => <div key={i}>{h}</div>)}
            </div>
          )}
        </div>
      )}

      <div style={{ display: 'flex', gap: 6, marginTop: 7, flexWrap: 'wrap' }}>
        {place.phone && (
          <ActionChip onClick={() => openExternal(`tel:${place.phone!.replace(/\s/g, '')}`)}>
            ☏ {place.phone}
          </ActionChip>
        )}
        {place.website && <ActionChip onClick={() => openExternal(place.website!)}>⧉ WEBSITE</ActionChip>}
        {place.mapsUri && <ActionChip onClick={() => openExternal(place.mapsUri!)}>◎ GOOGLE PAGE</ActionChip>}
      </div>
    </div>
  )
}

/* ── Turn-by-turn ────────────────────────────────────────────────────────────── */

/** The turn list, collapsed by default: the card answers "how long" first, and
 * "which way, exactly" only when asked. */
function StepList({ steps, open, onToggle }: {
  steps: RouteStep[]; open: boolean; onToggle: () => void
}): React.ReactElement {
  return (
    <div style={{ margin: '0.55rem 0.75rem 0', fontFamily: 'var(--font-ui)' }}>
      <button onClick={onToggle} style={{
        cursor: 'pointer', background: 'transparent', border: 'none', padding: 0,
        color: 'var(--hb-cyan)', fontFamily: 'var(--font-ui)',
        fontSize: '0.8125rem', letterSpacing: '0.14em', fontWeight: 700,
      }}>{open ? '▾' : '▸'} {steps.length} {steps.length === 1 ? 'STEP' : 'STEPS'}</button>
      {open && (
        <ol style={{
          margin: '5px 0 0', padding: 0, listStyle: 'none',
          maxHeight: 210, overflowY: 'auto', scrollbarWidth: 'thin',
        }}>
          {steps.map((s, i) => (
            <li key={i} style={{
              display: 'flex', gap: 8, padding: '3px 0',
              borderTop: i ? '1px solid rgba(var(--hb-accent-rgb),0.10)' : 'none',
            }}>
              <span style={{ flex: '0 0 auto', width: 20, color: 'var(--hb-text-faint)', fontSize: '0.8125rem' }}>
                {i + 1}
              </span>
              <span style={{ flex: 1, fontSize: '0.72rem', color: 'var(--hb-text-dim)', lineHeight: 1.35 }}>
                {s.transit ? <TransitRide leg={s.transit} fallback={s.instruction} /> : s.instruction}
              </span>
              <span style={{ flex: '0 0 auto', fontSize: '0.8125rem', color: 'var(--hb-text-faint)' }}>
                {fmtDistance(s.distanceM)}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

/** A ride, as a line badge in the line's own colour plus board/alight/times. */
function TransitRide({ leg, fallback }: { leg: TransitLeg; fallback: string }): React.ReactElement {
  const bg = leg.color || 'rgba(var(--hb-accent-rgb),0.35)'
  const fg = leg.textColor || tones.white
  return (
    <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 2 }}>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        <span style={{
          padding: '0 6px', borderRadius: 'var(--r-xs)', background: bg, color: fg,
          fontWeight: 700, fontSize: '0.8125rem', letterSpacing: '0.04em',
        }}>{[leg.vehicleName, leg.line].filter(Boolean).join(' ') || 'TRANSIT'}</span>
        <span style={{ color: tones.white }}>{leg.headsign ? `→ ${leg.headsign}` : fallback}</span>
      </span>
      <span>
        {leg.from && <>Board at <b>{leg.from}</b>{leg.depart ? ` ${leg.depart}` : ''}</>}
        {leg.to && <> · off at <b>{leg.to}</b>{leg.arrive ? ` ${leg.arrive}` : ''}</>}
        {leg.stops ? ` · ${leg.stops} stops` : ''}
      </span>
    </span>
  )
}

/** The rides of a transit trip in one compact strip above the turn list. */
function TransitStrip({ steps }: { steps: RouteStep[] }): React.ReactElement | null {
  const rides = steps.filter(s => s.transit)
  if (!rides.length) return null
  return (
    <div style={{ margin: '0.55rem 0.75rem 0', fontFamily: 'var(--font-ui)', fontSize: '0.8125rem',
      color: 'var(--hb-text-dim)', display: 'flex', flexDirection: 'column', gap: 6 }}>
      {rides.map((s, i) => <TransitRide key={i} leg={s.transit!} fallback={s.instruction} />)}
    </div>
  )
}

/* ── Actions ─────────────────────────────────────────────────────────────────── */

function MapActions({ target, place, via }: {
  target?: MapNavigate; place?: MapPlace; via?: ViaStop[]
}): React.ReactElement | null {
  if (!target) return null
  // Naming the destination matters once a place is open: the same button now
  // means "take me to THIS one", and an unlabelled NAVIGATE would be a coin flip.
  const label = place ? `▸ NAVIGATE · ${place.name.toUpperCase()}` : '▸ NAVIGATE'
  return (
    <div style={{ display: 'flex', gap: 8, padding: '0.6rem 0.75rem 0' }}>
      <ActionChip filled grow onClick={() => openExternal(mapsDirUrl(target, via))}>{label}</ActionChip>
      <ActionChip grow onClick={() => openExternal(mapsDirUrl(target, via))}>⧉ OPEN IN MAPS</ActionChip>
    </div>
  )
}

function ActionChip({ filled, grow, onClick, children }: {
  filled?: boolean; grow?: boolean; onClick: () => void; children: React.ReactNode
}): React.ReactElement {
  return (
    <button onClick={onClick} style={{
      flex: grow ? 1 : '0 0 auto', cursor: 'pointer',
      padding: grow ? '0.55rem 0.5rem' : '0.35rem 0.6rem',
      maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
      background: filled ? 'rgba(var(--hb-accent-rgb),0.16)' : 'transparent',
      border: `1px solid rgba(var(--hb-accent-rgb),${filled ? 0.45 : 0.25})`, borderRadius: 'var(--r-xs)',
      color: filled ? 'var(--hb-cyan-bright)' : 'var(--hb-text-dim)',
      fontFamily: 'var(--font-ui)', fontSize: '0.72rem', fontWeight: 700,
      letterSpacing: '0.14em', textTransform: 'uppercase',
    }}>{children}</button>
  )
}

/**
 * The owner's own position: the familiar blue dot with a soft halo and a
 * standing caption, so it reads as "you" at a glance among accent-coloured
 * place pins without having to hover anything.
 */
function youMarker(m: MapMarker): maplibregl.Marker {
  const wrap = document.createElement('div')
  wrap.style.cssText = 'display:flex;flex-direction:column;align-items:center;pointer-events:none'
  const dot = document.createElement('div')
  dot.style.cssText =
    `width:16px;height:16px;border-radius:50%;background:${tones.mapHere};` +
    `border:2.5px solid ${tones.white};box-shadow:0 0 0 7px ${fade(tones.mapHere, 0.25)},0 0 10px ${fade(tones.mapHere, 0.8)}`
  const caption = document.createElement('div')
  caption.textContent = m.label ?? 'YOU ARE HERE'
  caption.style.cssText =
    `margin-top:6px;padding:1px 5px;border-radius:4px;background:${fade(tones.inkTeal, 0.85)};` +
    `color:${tones.mapHereText};font-family:var(--font-ui);font-size:10px;font-weight:700;` +
    'letter-spacing:0.12em;white-space:nowrap'
  wrap.appendChild(dot)
  wrap.appendChild(caption)
  // Anchored on the dot, not the caption: the point is the position.
  return new maplibregl.Marker({ element: wrap, anchor: 'top', offset: [0, -8] }).setLngLat([m.lng, m.lat])
}

function ParseError({ raw }: { raw: string }): React.ReactElement {
  return (
    <div style={{
      margin: '0.75rem 0', padding: '0.6rem 0.75rem',
      background: fade(tones.red, 0.09), border: `1px solid ${fade(tones.red, 0.35)}`,
      fontFamily: 'var(--font-ui)', fontSize: '0.72rem', letterSpacing: '0.05em', color: tones.red,
    }}>Map — could not parse<div style={{ color: 'var(--hb-text-faint)', marginTop: 4 }}>{raw.slice(0, 120)}</div></div>
  )
}

function Materializing(): React.ReactElement {
  return (
    <div className="hb-glass-sm" style={{
      margin: '0.75rem 0', padding: '0.75rem', border: '1px solid var(--hb-edge)',
      background: fade(tones.mapPanel, 0.55),
    }}>
      <Skeleton height={220} radius={8} />
      <div style={{ marginTop: 10 }}>
        <SkeletonText lines={1} lastWidth="42%" lineHeight={11} />
      </div>
    </div>
  )
}
