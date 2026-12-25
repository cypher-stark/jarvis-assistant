package com.starrk.jarvis

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

data class ServerSettings(
    val baseUrl: String = BuildConfig.DEFAULT_SERVER,
    val deviceLabel: String = "Android",
    val appKey: String = BuildConfig.DEFAULT_APP_KEY,
    val level: String = "minimal",
    val speakReplies: Boolean = true,
    val geminiApiKey: String = "",
    val selectedModel: String = "gemini-2.5-flash",
    val connectionMode: String = "auto", // "auto", "direct", "mac_server"
)

class AppPrefs(context: Context) {
    private val sp = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)

    fun load(): ServerSettings {
        val storedBase = sp.getString("base", "") ?: ""
        val storedKey = sp.getString("key", "") ?: ""
        val rawModel = sp.getString("gemini_model", "gemini-2.5-flash") ?: "gemini-2.5-flash"
        val cleanModel = if (rawModel == "gemini-1.5-pro") "gemini-2.5-flash" else rawModel
        return ServerSettings(
            baseUrl = storedBase.takeIf { it.isNotBlank() && it != "http://10.0.2.2:8765" }
                ?: BuildConfig.DEFAULT_SERVER,
            deviceLabel = sp.getString("device", "Android") ?: "Android",
            appKey = storedKey.ifBlank { BuildConfig.DEFAULT_APP_KEY },
            level = sp.getString("level", "minimal") ?: "minimal",
            speakReplies = sp.getBoolean("speak", true),
            geminiApiKey = sp.getString("gemini_key", "") ?: "",
            selectedModel = cleanModel,
            connectionMode = sp.getString("conn_mode", "auto") ?: "auto",
        )
    }

    fun save(s: ServerSettings) {
        sp.edit()
            .putString("base", s.baseUrl)
            .putString("device", s.deviceLabel)
            .putString("key", s.appKey)
            .putString("level", s.level)
            .putBoolean("speak", s.speakReplies)
            .putString("gemini_key", s.geminiApiKey)
            .putString("gemini_model", s.selectedModel)
            .putString("conn_mode", s.connectionMode)
            .apply()
    }

    fun loadMessages(): List<ChatMessage> {
        val raw = sp.getString("local_messages", "") ?: return emptyList()
        if (raw.isBlank()) return emptyList()
        return runCatching {
            val arr = JSONArray(raw)
            buildList {
                for (i in 0 until arr.length()) {
                    val obj = arr.getJSONObject(i)
                    val id = obj.optLong("id", (i + 1).toLong())
                    val role = if (obj.optString("role") == "USER") Role.USER else Role.JARVIS
                    val text = obj.optString("text", "")
                    if (text.isNotBlank()) add(ChatMessage(id = id, role = role, text = text))
                }
            }
        }.getOrDefault(emptyList())
    }

    fun saveMessages(messages: List<ChatMessage>) {
        val arr = JSONArray()
        for (m in messages.takeLast(30)) {
            arr.put(
                JSONObject()
                    .put("id", m.id)
                    .put("role", m.role.name)
                    .put("text", m.text)
            )
        }
        sp.edit().putString("local_messages", arr.toString()).apply()
    }

    fun clearMessages() {
        sp.edit().remove("local_messages").apply()
    }
}
