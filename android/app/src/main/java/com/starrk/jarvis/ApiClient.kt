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
 * Retrofit over OkHttp talking either to personal_server/server.py or directly
 * to Google Gemini REST API in Standalone mode. Secrets stay on the user's device.
 */
object ApiClient {
    private val http = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(75, TimeUnit.SECONDS) // "high" thinking may take up to 60s
        .writeTimeout(15, TimeUnit.SECONDS)
        .build()

    private val FALLBACK_MODELS = listOf(
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
    )

    @Volatile
    private var cachedBase: String? = null

    @Volatile
    private var cachedApi: JarvisApi? = null

    private fun normalizeBase(base: String): String {
        val raw = base.trim().trimEnd('/')
        require(raw.isNotBlank()) { "Mac server URL is blank — set it in ⚙ or switch to Standalone Gemini mode." }
        return if (raw.startsWith("http://") || raw.startsWith("https://")) raw else "http://$raw"
    }

    private fun service(base: String): JarvisApi {
        val clean = normalizeBase(base)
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
        val data = unwrap(
            service(base).quick(
                keyOrNull(key),
                QuickRequest(prompt, device, level, skipFirestorePush),
            )
        )
        data.reply?.takeIf { it.isNotBlank() }
            ?: throw IllegalStateException("Empty reply from server")
    }

    /** Reachability + auth check; /health is public, so also probe /api/history. */
    suspend fun health(base: String, key: String, device: String = "Android"): String = withContext(Dispatchers.IO) {
        val url = normalizeBase(base)
        val api = service(url)
        unwrap(api.health(keyOrNull(key)))
        unwrap(api.history(keyOrNull(key), device))
        url
    }

    suspend fun reset(base: String, device: String, key: String) = withContext(Dispatchers.IO) {
        unwrap(service(base).reset(keyOrNull(key), ResetRequest(device)))
    }

    private val geminiService: GeminiDirectApi by lazy {
        Retrofit.Builder()
            .baseUrl("https://generativelanguage.googleapis.com/")
            .client(http)
            .addConverterFactory(GsonConverterFactory.create())
            .build()
            .create(GeminiDirectApi::class.java)
    }

    suspend fun geminiDirect(
        apiKey: String,
        prompt: String,
        history: List<ChatMessage>,
        model: String = "gemini-2.5-flash",
        level: String = "minimal",
    ): String = withContext(Dispatchers.IO) {
        val cleanKey = apiKey.trim()
        if (cleanKey.isBlank()) {
            throw IllegalArgumentException("Gemini API key is missing — tap ⚙ Settings to add yours.")
        }

        val contentsList = mutableListOf<GeminiContent>()
        for (msg in history.takeLast(12)) {
            val roleStr = if (msg.role == Role.USER) "user" else "model"
            contentsList.add(GeminiContent(role = roleStr, parts = listOf(GeminiPart(text = msg.text))))
        }
        if (contentsList.lastOrNull()?.role != "user" ||
            contentsList.lastOrNull()?.parts?.firstOrNull()?.text != prompt
        ) {
            contentsList.add(GeminiContent(role = "user", parts = listOf(GeminiPart(text = prompt))))
        }

        val styleHint = when (level) {
            "minimal" -> "Keep replies crisp and natural (1-4 sentences unless more detail is asked)."
            "high" -> "Think deeply and provide a well-structured, thorough answer."
            else -> "Be direct, practical, clear, and concise."
        }
        val systemInstruction = GeminiSystemInstruction(
            parts = listOf(
                GeminiPart(
                    text = "You are JARVIS, a capable personal AI assistant on Android. $styleHint"
                )
            )
        )
        val temp = when (level) {
            "minimal" -> 0.4f
            "high" -> 0.9f
            else -> 0.7f
        }

        val ladder = (listOf(model.trim().ifBlank { "gemini-2.5-flash" }) + FALLBACK_MODELS).distinct()
        var lastError: Exception? = null

        for (candidateModel in ladder) {
            val thinkingCfg = if (level == "minimal" && candidateModel.startsWith("gemini-2.5-flash")) {
                GeminiThinkingConfig(thinkingBudget = 0)
            } else null

            val request = GeminiRequest(
                contents = contentsList,
                systemInstruction = systemInstruction,
                generationConfig = GeminiGenerationConfig(
                    temperature = temp,
                    thinkingConfig = thinkingCfg,
                ),
            )

            val resp = geminiService.generateContent(cleanKey, candidateModel, request)
            if (resp.isSuccessful) {
                val parts = resp.body()?.candidates?.firstOrNull()?.content?.parts.orEmpty()
                val replyText = parts
                    .filter { it.thought != true }
                    .mapNotNull { it.text }
                    .joinToString("")
                    .trim()
                if (replyText.isNotBlank()) return@withContext replyText
                lastError = IllegalStateException("Empty response from $candidateModel")
                continue
            }

            val code = resp.code()
            val errBody = resp.errorBody()?.string().orEmpty()
            val apiMsg = runCatching {
                JSONObject(errBody).getJSONObject("error").getString("message")
            }.getOrNull() ?: "HTTP $code"

            if (code == 400 || code == 401 || code == 403) {
                throw IllegalStateException("Gemini API key/request rejected ($code): $apiMsg")
            }
            lastError = IllegalStateException("Gemini Error ($candidateModel, HTTP $code): $apiMsg")
            if (code !in listOf(404, 429, 500, 503)) break
        }
        throw (lastError ?: IllegalStateException("No Gemini model answered"))
    }
}

/** Direct Gemini API Wire Models */
data class GeminiPart(
    val text: String? = null,
    @SerializedName("thought") val thought: Boolean? = null,
)

data class GeminiContent(val role: String, val parts: List<GeminiPart>)
data class GeminiSystemInstruction(val parts: List<GeminiPart>)
data class GeminiThinkingConfig(@SerializedName("thinkingBudget") val thinkingBudget: Int)
data class GeminiGenerationConfig(
    val temperature: Float? = null,
    val maxOutputTokens: Int? = null,
    val thinkingConfig: GeminiThinkingConfig? = null,
)

data class GeminiRequest(
    val contents: List<GeminiContent>,
    val systemInstruction: GeminiSystemInstruction? = null,
    val generationConfig: GeminiGenerationConfig? = null,
)

data class GeminiCandidate(val content: GeminiContent?)
data class GeminiResponse(val candidates: List<GeminiCandidate>?)

interface GeminiDirectApi {
    @POST("v1beta/models/{model}:generateContent")
    suspend fun generateContent(
        @Header("x-goog-api-key") apiKey: String,
        @retrofit2.http.Path("model") model: String,
        @Body body: GeminiRequest,
    ): Response<GeminiResponse>
}
