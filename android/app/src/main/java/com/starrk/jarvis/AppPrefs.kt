package com.starrk.jarvis

import android.content.Context

data class ServerSettings(
    val baseUrl: String = BuildConfig.DEFAULT_SERVER,
    val deviceLabel: String = "Android",
    val appKey: String = BuildConfig.DEFAULT_APP_KEY,
    val level: String = "minimal",
    val speakReplies: Boolean = false,
)

class AppPrefs(context: Context) {
    private val sp = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)

    fun load(): ServerSettings {
        val storedBase = sp.getString("base", "") ?: ""
        val storedKey = sp.getString("key", "") ?: ""
        return ServerSettings(
            // A fresh clone still points at the emulator; locally built APKs
            // auto-use the Tailscale/LAN server from gitignored local.properties.
            baseUrl = storedBase.takeIf { it.isNotBlank() && it != "http://10.0.2.2:8765" }
                ?: BuildConfig.DEFAULT_SERVER,
            deviceLabel = sp.getString("device", "Android") ?: "Android",
            appKey = storedKey.ifBlank { BuildConfig.DEFAULT_APP_KEY },
            level = sp.getString("level", "minimal") ?: "minimal",
            speakReplies = sp.getBoolean("speak", false),
        )
    }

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
