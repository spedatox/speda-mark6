// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.Manifest
import android.content.ContentProviderOperation
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.net.Uri
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.provider.ContactsContract.CommonDataKinds.Photo
import android.provider.ContactsContract.CommonDataKinds.StructuredName
import android.provider.ContactsContract.Data
import android.provider.ContactsContract.RawContacts
import android.util.Log
import androidx.compose.ui.graphics.asAndroidPath
import androidx.compose.ui.graphics.vector.PathParser
import com.speda.heartbreaker.designsystem.brand.AgentMarks
import com.speda.heartbreaker.designsystem.brand.Brands
import java.io.ByteArrayOutputStream

/**
 * Agents in the phone's contacts. Phone apps show a caller by its contact and otherwise
 * by number, whatever name the call itself carries, so without this nobody sees who rings.
 */
class AgentContacts(context: Context) {

    private val app = context.applicationContext

    fun permitted() = PERMISSIONS.all { app.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED }

    /** Save [agent] unless its number is already a contact; the owner's own edits always stand. */
    fun ensure(agent: String, caller: String, number: String) {
        if (!permitted()) return
        try {
            if (known(number)) return
            fun row(type: String) = ContentProviderOperation.newInsert(Data.CONTENT_URI)
                .withValueBackReference(Data.RAW_CONTACT_ID, 0).withValue(Data.MIMETYPE, type)
            app.contentResolver.applyBatch(ContactsContract.AUTHORITY, arrayListOf(
                ContentProviderOperation.newInsert(RawContacts.CONTENT_URI)
                    .withValue(RawContacts.ACCOUNT_TYPE, null).withValue(RawContacts.ACCOUNT_NAME, null).build(),
                row(StructuredName.CONTENT_ITEM_TYPE)
                    .withValue(StructuredName.DISPLAY_NAME, Brands.BRANDS[agent]?.name ?: caller).build(),
                row(Phone.CONTENT_ITEM_TYPE).withValue(Phone.NUMBER, number)
                    .withValue(Phone.TYPE, Phone.TYPE_CUSTOM).withValue(Phone.LABEL, "SPEDA").build(),
                row(Photo.CONTENT_ITEM_TYPE).withValue(Photo.PHOTO, portrait(agent, caller)).build(),
            ))
        } catch (error: Exception) {
            // The call matters more than its caption.
            Log.w("AgentCall", "agent contact could not be saved", error)
        }
    }

    private fun known(number: String): Boolean = app.contentResolver.query(
        Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(number)),
        arrayOf(ContactsContract.PhoneLookup._ID), null, null, null)?.use { it.count > 0 } ?: false

    /** The agent's emblem in white on its own colour, or its initial when it has no emblem. */
    private fun portrait(agent: String, caller: String): ByteArray {
        val bitmap = Bitmap.createBitmap(SIZE, SIZE, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.drawColor(android.graphics.Color.parseColor(Brands.AGENT_COLORS[agent] ?: Brands.AGENT_COLORS.getValue("speda")))
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = android.graphics.Color.WHITE }
        val mark = AgentMarks.PATHS[agent]
        if (mark != null) {
            val path = PathParser().parsePathString(mark).toPath().asAndroidPath()
            if (agent == "optimus") path.fillType = Path.FillType.EVEN_ODD
            // Phone apps crop the photo to a circle, so the emblem keeps clear of the corners.
            path.transform(Matrix().apply {
                setScale(SIZE * 0.5f / 100f, SIZE * 0.5f / 100f)
                postTranslate(SIZE * 0.25f, SIZE * 0.25f)
            })
            canvas.drawPath(path, paint)
        } else {
            paint.textSize = SIZE * 0.5f
            paint.textAlign = Paint.Align.CENTER
            canvas.drawText(caller.take(1), SIZE / 2f, SIZE / 2f - (paint.ascent() + paint.descent()) / 2, paint)
        }
        return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
    }

    companion object {
        val PERMISSIONS = listOf(Manifest.permission.READ_CONTACTS, Manifest.permission.WRITE_CONTACTS)
        private const val SIZE = 512
    }
}
