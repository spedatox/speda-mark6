// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.speda.heartbreaker.HeartbreakerApp
import kotlinx.coroutines.CancellationException

/**
 * One bridge pass, started by a push wake or the 15-minute recovery schedule.
 * A failed pass retries with backoff; results already journaled are never lost,
 * only resent. minSdk 31 runs expedited work as an expedited job, so no
 * foreground notification is needed for the push path.
 */
class DeviceBridgeWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {

    override suspend fun doWork(): Result {
        val graph = (applicationContext as? HeartbreakerApp)?.graph ?: return Result.success()
        return try {
            graph.bridge.runPass()
            Result.success()
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            if (runAttemptCount < 5) Result.retry() else Result.failure()
        }
    }
}
