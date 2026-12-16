// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/** Signs bridge requests. The JVM tests substitute a software key. */
interface BridgeSigner {
    /** Base64 DER SubjectPublicKeyInfo, as the server's `load_public_key` expects. */
    val publicKey: String
    /** Base64 DER ECDSA P-256 / SHA-256 signature. */
    fun sign(payload: ByteArray): String
}

/**
 * The phone's bridge identity: a non-exportable P-256 key in the Android
 * Keystore. The private half never leaves the secure hardware, so a copied API
 * key alone cannot claim commands or forge results. Clearing app data removes
 * the key, which is why re-enrolling creates a new executor identity server-side.
 */
class KeystoreBridgeSigner : BridgeSigner {

    private fun entry(): KeyStore.PrivateKeyEntry {
        val store = KeyStore.getInstance(PROVIDER).apply { load(null) }
        (store.getEntry(ALIAS, null) as? KeyStore.PrivateKeyEntry)?.let { return it }
        KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER).apply {
            initialize(
                KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                    .setDigests(KeyProperties.DIGEST_SHA256)
                    .build(),
            )
        }.generateKeyPair()
        return store.getEntry(ALIAS, null) as KeyStore.PrivateKeyEntry
    }

    override val publicKey: String
        get() = Base64.encodeToString(entry().certificate.publicKey.encoded, Base64.NO_WRAP)

    override fun sign(payload: ByteArray): String {
        val key: PrivateKey = entry().privateKey
        val signature = Signature.getInstance("SHA256withECDSA").apply {
            initSign(key)
            update(payload)
        }.sign()
        return Base64.encodeToString(signature, Base64.NO_WRAP)
    }

    /** Forget the key so the next enrollment starts a fresh identity. */
    fun reset() {
        KeyStore.getInstance(PROVIDER).apply { load(null) }.deleteEntry(ALIAS)
    }

    private companion object {
        const val PROVIDER = "AndroidKeyStore"
        const val ALIAS = "hb_bridge_sign_v1"
    }
}
