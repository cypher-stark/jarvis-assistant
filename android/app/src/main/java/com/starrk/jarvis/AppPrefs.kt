package com.starrk.jarvis

import android.content.Context

data class ServerSettings(
    val baseUrl: String = BuildConfig.DEFAULT_SERVER,
    val deviceLabel: String = "Android",
    val appKey: String = "",
    val level: String = "minimal",
    val speakReplies: Boolean = false,
)

class AppPrefs(context: Context) {
    private val sp = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)

    fun load(): ServerSettings = ServerSettings(
        baseUrl = sp.getString("base", BuildConfig.DEFAULT_SERVER) ?: BuildConfig.DEFAULT_SERVER,
        deviceLabel = sp.getString("device", "Android") ?: "Android",
        appKey = sp.getString("key", "") ?: "",
        level = sp.getString("level", "minimal") ?: "minimal",
        speakReplies = sp.getBoolean("speak", false),
    )

    fun save(s: ServerSettings) {
        sp.edit()
            .putString("base", s.baseUrl)
            .putString("device", s.deviceLabel)
            .putString("key", s.appKey)
            .putString("level", s.level)
            .putBoolean("speak", s.speakReplies)
            .apply()
    }
}
