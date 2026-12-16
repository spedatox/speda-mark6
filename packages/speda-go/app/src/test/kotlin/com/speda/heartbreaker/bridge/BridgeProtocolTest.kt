// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * Pins the phone to the server byte for byte. The vectors are generated from
 * the server's own `digest` and `signing_payload`, and
 * tests/test_device_bridge_vectors.py checks the same file against the server.
 */
class BridgeProtocolTest {

    private val vectors = Json.parseToJsonElement(
        javaClass.classLoader!!.getResource("fixtures/device_bridge_v1.json")!!.readText(),
    ).jsonObject

    @Test
    fun canonicalJsonAndDigestMatchTheServer() {
        val digests = vectors["digests"]!!.jsonArray
        assertTrue(digests.size >= 3)
        for (item in digests) {
            val o = item.jsonObject
            val value = o["value"]!!
            assertEquals(o["canonical"]!!.jsonPrimitive.content, BridgeProtocol.canonical(value))
            assertEquals(o["digest"]!!.jsonPrimitive.content, BridgeProtocol.digest(value))
        }
    }

    @Test
    fun signingPayloadMatchesTheServer() {
        for (item in vectors["signing"]!!.jsonArray) {
            val o = item.jsonObject
            val payload = BridgeProtocol.signingPayload(
                o["enrollment_id"]!!.jsonPrimitive.content, o["method"]!!.jsonPrimitive.content,
                o["path"]!!.jsonPrimitive.content, o["timestamp"]!!.jsonPrimitive.content,
                o["body"]!!.jsonPrimitive.content.toByteArray(Charsets.UTF_8),
            )
            assertEquals(o["payload"]!!.jsonPrimitive.content, payload.toString(Charsets.UTF_8))
        }
    }

    @Test
    fun fractionalNumbersAreRefusedBecauseTheirTextDiffersAcrossLanguages() {
        assertThrows(IllegalArgumentException::class.java) {
            BridgeProtocol.digest(buildJsonObject { put("battery", JsonPrimitive(0.5)) })
        }
    }

    @Test
    fun aSoftwareP256SignatureOverThePayloadVerifies() {
        // The Keystore key is the same algorithm; this keeps the JCA names honest.
        val pair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
        val payload = BridgeProtocol.signingPayload("0".repeat(32), "get", "/device-bridge/state", "1", ByteArray(0))
        val signature = Signature.getInstance("SHA256withECDSA").apply { initSign(pair.private); update(payload) }.sign()
        val verifier = Signature.getInstance("SHA256withECDSA").apply { initVerify(pair.public); update(payload) }
        assertTrue(verifier.verify(signature))
        assertEquals("GET", payload.toString(Charsets.UTF_8).lines()[1])
    }
}
