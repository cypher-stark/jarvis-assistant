package com.starrk.jarvis

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Direct client for personal_server/server.py — no pairing token, no login.
 * The Gemini API key stays on the server; never put it in this APK.
 */
object ApiClient {
    private const val JSON_MIME = "application/json; charset=utf-8"
    private val json = JSON_MIME.toMediaType()

    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(75, TimeUnit.SECONDS) // "high" thinking may take up to 60s
        .writeTimeout(15, TimeUnit.SECONDS)
        .build()

    suspend fun quick(
        base: String,
        prompt: String,
        device: String,
        level: String,
        key: String,
    ): String = withContext(Dispatchers.IO) {
        val body = JSONObject()
            .put("prompt", prompt)
            .put("deviceLabel", device)
            .put("thinkingLevel", level)
            .toString()
            .toRequestBody(json)

        val request = Request.Builder()
            .url("${base.trimEnd('/')}/api/assistant/quick")
            .post(body)
            .apply { if (key.isNotBlank()) header("X-App-Key", key) }
            .build()

        http.newCall(request).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                val err = runCatching { JSONObject(raw).optString("error") }.getOrNull()
                throw IllegalStateException(err?.takeIf { it.isNotBlank() } ?: "HTTP ${resp.code}")
            }
            JSONObject(raw).optString("reply").takeIf { it.isNotBlank() }
                ?: throw IllegalStateException("Empty reply from server")
        }
    }

    suspend fun health(base: String, key: String): String = withContext(Dispatchers.IO) {
        val request = Request.Builder()
            .url("${base.trimEnd('/')}/health")
            .get()
            .apply { if (key.isNotBlank()) header("X-App-Key", key) }
            .build()

        http.newCall(request).execute().use { resp ->
            if (!resp.isSuccessful) throw IllegalStateException("HTTP ${resp.code}")
            JSONObject(resp.body?.string().orEmpty()).optString("url", base)
        }
    }

    suspend fun reset(base: String, device: String, key: String) = withContext(Dispatchers.IO) {
        val body = JSONObject().put("deviceLabel", device).toString().toRequestBody(json)
        val request = Request.Builder()
            .url("${base.trimEnd('/')}/api/reset")
            .post(body)
            .apply { if (key.isNotBlank()) header("X-App-Key", key) }
            .build()
        http.newCall(request).execute().use { resp ->
            if (!resp.isSuccessful) throw IllegalStateException("HTTP ${resp.code}")
        }
    }
}
