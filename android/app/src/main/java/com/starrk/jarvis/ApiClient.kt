package com.starrk.jarvis

import com.google.gson.annotations.SerializedName
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import org.json.JSONObject
import retrofit2.Response
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.Header
import retrofit2.http.POST
import retrofit2.http.Query
import java.util.concurrent.TimeUnit

/** Wire models for personal_server/server.py (same contract as Continuum). */
data class QuickRequest(
    val prompt: String,
    @SerializedName("deviceLabel") val deviceLabel: String,
    @SerializedName("thinkingLevel") val thinkingLevel: String,
    @SerializedName("skipFirestorePush") val skipFirestorePush: Boolean = false,
)
data class QuickResponse(
    val reply: String? = null,
    @SerializedName("deviceLabel") val deviceLabel: String? = null,
    @SerializedName("thinkingLevel") val thinkingLevel: String? = null,
)
data class HealthResponse(val ok: Boolean = false, val url: String? = null)
data class ResetRequest(@SerializedName("deviceLabel") val deviceLabel: String = "")

interface JarvisApi {
    @POST("api/assistant/quick")
    suspend fun quick(
        @Header("X-App-Key") key: String?,
        @Body body: QuickRequest,
    ): Response<QuickResponse>

    @GET("health")
    suspend fun health(@Header("X-App-Key") key: String?): Response<HealthResponse>

    @GET("api/history")
    suspend fun history(
        @Header("X-App-Key") key: String?,
        @Query("deviceLabel") deviceLabel: String,
    ): Response<Map<String, Any?>>

    @POST("api/reset")
    suspend fun reset(
        @Header("X-App-Key") key: String?,
        @Body body: ResetRequest,
    ): Response<Map<String, Any?>>
}

/**
 * Retrofit over OkHttp, talking directly to personal_server/server.py.
 * No pairing token, no login; optional X-App-Key only if the server requires it.
 * The Gemini key always stays on the server, never in this APK.
 */
object ApiClient {
    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(75, TimeUnit.SECONDS) // "high" thinking may take up to 60s
        .writeTimeout(15, TimeUnit.SECONDS)
        .build()

    @Volatile
    private var cachedBase: String? = null

    @Volatile
    private var cachedApi: JarvisApi? = null

    private fun service(base: String): JarvisApi {
        val raw = base.trim().trimEnd('/')
        val withScheme = if (raw.startsWith("http://") || raw.startsWith("https://")) raw else "http://$raw"
        val clean = withScheme
        if (clean == cachedBase) cachedApi?.let { return it }
        synchronized(this) {
            if (clean != cachedBase || cachedApi == null) {
                cachedApi = Retrofit.Builder()
                    .baseUrl("$clean/")
                    .client(http)
                    .addConverterFactory(GsonConverterFactory.create())
                    .build()
                    .create(JarvisApi::class.java)
                cachedBase = clean
            }
            return cachedApi!!
        }
    }

    private fun <T> unwrap(resp: Response<T>): T {
        if (!resp.isSuccessful) {
            val err = runCatching { JSONObject(resp.errorBody()?.string().orEmpty()).optString("error") }
                .getOrNull()
            throw IllegalStateException(err?.takeIf { it.isNotBlank() } ?: "HTTP ${resp.code()}")
        }
        return resp.body() ?: throw IllegalStateException("Empty response from server")
    }

    private fun keyOrNull(key: String): String? = key.trim().ifBlank { null }

    suspend fun quick(
        base: String,
        prompt: String,
        device: String,
        level: String,
        key: String,
        skipFirestorePush: Boolean = false,
    ): String = withContext(Dispatchers.IO) {
        val data = unwrap(service(base).quick(
            keyOrNull(key),
            QuickRequest(prompt, device, level, skipFirestorePush),
        ))
        data.reply?.takeIf { it.isNotBlank() }
            ?: throw IllegalStateException("Empty reply from server")
    }

    /** Reachability + auth check; /health is public, so also probe /api/history. */
    suspend fun health(base: String, key: String, device: String = "Android"): String = withContext(Dispatchers.IO) {
        val clean = base.trim().trimEnd('/')
        val url = if (clean.startsWith("http://") || clean.startsWith("https://")) clean else "http://$clean"
        val api = service(base)
        unwrap(api.health(keyOrNull(key)))
        unwrap(api.history(keyOrNull(key), device))
        url
    }

    suspend fun reset(base: String, device: String, key: String) = withContext(Dispatchers.IO) {
        unwrap(service(base).reset(keyOrNull(key), ResetRequest(device)))
    }
}
