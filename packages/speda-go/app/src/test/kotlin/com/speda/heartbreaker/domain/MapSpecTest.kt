// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Parser/decoder gate for the ```map fence. Covers the streaming-safety contract
 * (half JSON → null, not a crash), lenient field defaulting, and the Google
 * polyline decode against a published reference vector.
 */
class MapSpecTest {

    @Test
    fun parses_full_spec_with_routes_and_markers() {
        val raw = """
        {
          "title": "ROUTE_HOME",
          "center": { "lat": 41.04, "lng": 29.01 },
          "zoom": 12,
          "markers": [
            { "lat": 41.04, "lng": 29.01, "label": "YOU", "kind": "origin" },
            { "lat": 41.11, "lng": 29.02, "label": "HOME", "kind": "destination" }
          ],
          "routes": [
            { "polyline": "abc", "label": "VIA D-100", "durationMin": 34,
              "noTrafficMin": 22, "distanceKm": 18.4, "mode": "drive", "primary": true }
          ],
          "navigate": { "lat": 41.11, "lng": 29.02, "mode": "drive", "label": "HOME" },
          "autoNavigate": true
        }
        """.trimIndent()

        val spec = parseMapSpec(raw)!!
        assertEquals("ROUTE_HOME", spec.title)
        assertEquals(2, spec.markers.size)
        assertEquals("origin", spec.markers[0].kind)
        assertEquals(1, spec.routes.size)
        assertTrue(spec.autoNavigate)
        assertEquals(41.11, spec.navigate!!.lat, 1e-9)

        val primary = spec.primaryRoute!!
        assertTrue(primary.primary)
        assertEquals(12, primary.trafficDelayMin)   // 34 − 22
    }

    @Test
    fun marker_kind_defaults_to_pin_and_unknown_keys_ignored() {
        val spec = parseMapSpec(
            """{ "markers": [ { "lat": 1.0, "lng": 2.0, "wat": "x" } ] }"""
        )!!
        assertEquals("pin", spec.markers[0].kind)
    }

    @Test
    fun half_streamed_json_returns_null_not_crash() {
        assertNull(parseMapSpec("""{ "markers": [ { "lat": 41.0, "lng": 2"""))
        assertTrue(looksIncomplete("""{ "routes": [ { "polyline": "ab"""))
    }

    @Test
    fun empty_but_valid_json_is_null() {
        // Valid JSON with nothing renderable → null so the fence shows the code block,
        // not an empty map card.
        assertNull(parseMapSpec("""{ "title": "X" }"""))
    }

    @Test
    fun route_without_polyline_is_dropped() {
        val spec = parseMapSpec(
            """{ "markers":[{"lat":1.0,"lng":2.0}], "routes": [ { "label": "no geometry" } ] }"""
        )!!
        assertEquals(0, spec.routes.size)
        assertEquals(1, spec.markers.size)
    }

    @Test
    fun traffic_delay_null_when_no_congestion() {
        val spec = parseMapSpec(
            """{ "routes":[{"polyline":"a","durationMin":20,"noTrafficMin":22,"primary":true}] }"""
        )!!
        // duration <= noTraffic → no positive delay to report.
        assertNull(spec.primaryRoute!!.trafficDelayMin)
    }

    @Test
    fun places_id_alone_is_a_renderable_fence() {
        // A find_places answer carries no markers and no routes — the whole
        // result set is one id. It must not be treated as an empty fence.
        val spec = parseMapSpec("""{ "title": "BARBERS", "places": "pl_1a2b3c4d" }""")!!
        assertEquals("pl_1a2b3c4d", spec.places)
    }

    @Test
    fun parses_route_geometry_payload() {
        val body = """
        {
          "routeId": "r_1a2b3c4d",
          "polyline": "_p~iF~ps|U_ulLnnqC",
          "traffic": [
            { "end": 1, "speed": "NORMAL" },
            { "start": 1, "end": 2, "speed": "TRAFFIC_JAM" }
          ],
          "steps": [
            { "instruction": "Head north", "distanceM": 240, "maneuver": "DEPART" },
            { "distanceM": 90 }
          ]
        }
        """.trimIndent()

        val g = parseRouteGeometry(body)!!
        assertEquals(2, g.traffic.size)
        // startPolylinePointIndex is omitted by the API when it is 0.
        assertEquals(0, g.traffic[0].start)
        assertEquals("TRAFFIC_JAM", g.traffic[1].speed)
        // A step with no instruction is nothing to show — dropped, not blanked.
        assertEquals(1, g.steps.size)
        assertEquals("Head north", g.steps[0].instruction)
    }

    @Test
    fun route_geometry_without_a_line_is_null() {
        // No polyline means nothing to draw. Null keeps the card honest about
        // it rather than rendering a route card with no route.
        assertNull(parseRouteGeometry("""{ "routeId": "r_x", "polyline": "" }"""))
        assertNull(parseRouteGeometry("not json"))
    }

    @Test
    fun parses_place_set_and_drops_placeless_rows() {
        val body = """
        {
          "placesId": "pl_1a2b3c4d",
          "places": [
            { "name": "Kuafor Emre", "lat": 40.21, "lng": 28.99, "rating": 4.6,
              "reviews": 231, "openNow": true, "hours": ["Monday: 09:00-20:00"],
              "phone": "+90 224 000 00 00", "distanceKm": 0.8 },
            { "name": "No coordinates here" }
          ]
        }
        """.trimIndent()

        val places = parsePlaceSet(body)!!.places
        assertEquals(1, places.size)
        val p = places[0]
        assertEquals("Kuafor Emre", p.name)
        assertEquals(4.6, p.rating!!, 1e-9)
        assertEquals(true, p.openNow)
        assertEquals(1, p.hours.size)
        // Absent fields stay null so the card can hide them rather than print em-dashes.
        assertNull(p.website)
    }

    @Test
    fun parses_a_fence_written_without_braces() {
        // A real on-duty pharmacy answer (2026-12-15) carried only this line.
        val spec = parseMapSpec("\"places\": \"pl_c85038c0\"\n")!!
        assertEquals("pl_c85038c0", spec.places)
        // Still streaming: not a spec yet, and not wrapped into one.
        assertNull(parseMapSpec("\"places\": \"pl_c85"))
    }

    @Test
    fun place_set_centre_is_you_only_when_live() {
        fun set(kind: String?) = parsePlaceSet(
            """{"center": {"lat": 39.95, "lng": 32.88}, "centerKind": ${kind?.let { "\"$it\"" } ?: "null"}, "places": []}"""
        )!!
        val live = set("live").centreMarker()!!
        assertEquals("you", live.kind)
        assertEquals("YOU ARE HERE", live.label)
        assertEquals(39.95, live.lat, 1e-9)
        assertEquals("HOME", set("home").centreMarker()!!.label)
        assertEquals("origin", set("home").centreMarker()!!.kind)
        // Older sets carry no kind: never claimed as the owner's position.
        assertEquals("SEARCH CENTRE", set(null).centreMarker()!!.label)
        assertNull(parsePlaceSet("""{"places": []}""")!!.centreMarker())
    }

    @Test
    fun decodes_google_reference_polyline() {
        // Google's canonical example: "_p~iF~ps|U_ulLnnqC_mqNvxq`@" →
        // (38.5,-120.2), (40.7,-120.95), (43.252,-126.453).
        val pts = decodePolyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
        assertEquals(3, pts.size)
        assertEquals(38.5, pts[0].lat, 1e-5)
        assertEquals(-120.2, pts[0].lng, 1e-5)
        assertEquals(40.7, pts[1].lat, 1e-5)
        assertEquals(-120.95, pts[1].lng, 1e-5)
        assertEquals(43.252, pts[2].lat, 1e-5)
        assertEquals(-126.453, pts[2].lng, 1e-5)
    }

    @Test
    fun malformed_polyline_tail_stops_cleanly() {
        // A truncated encoded string must not throw — a half-streamed fence.
        val pts = decodePolyline("_p~iF~ps|U_ulL")
        assertTrue(pts.isNotEmpty())
    }
}
