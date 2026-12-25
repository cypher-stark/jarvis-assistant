package com.starrk.jarvis

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

enum class Role { USER, JARVIS }

data class ChatMessage(
    val id: Long,
    val role: Role,
    val text: String,
    val key: String = "local_$id",
)

data class UiState(
    val messages: List<ChatMessage> = emptyList(),
    val busy: Boolean = false,
    val listening: Boolean = false,
    val online: Boolean = false,
    val status: String = "connecting…",
    val settings: ServerSettings = ServerSettings(),
    val error: String? = null,
)

class ChatViewModel(private val prefs: AppPrefs) : ViewModel() {
    private val initialMessages = prefs.loadMessages()
    private val _state = MutableStateFlow(
        UiState(
            messages = initialMessages,
            settings = prefs.load(),
        )
    )
    val state: StateFlow<UiState> = _state.asStateFlow()

    /** Emits every assistant reply so MainActivity can speak it with TextToSpeech. */
    private val _speak = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val speak: SharedFlow<String> = _speak.asSharedFlow()

    private var nextId = (initialMessages.maxOfOrNull { it.id } ?: 0L) + 1L
    private var serverUrl = ""
    private var macReachable = false

    /** Set by MainActivity to mirror local messages into Firestore when enabled. */
    var onLocalMessage: ((ChatMessage) -> Unit)? = null

    /** True when Android is signed into Firestore and pushes turns itself. */
    var clientWritesFirestore: Boolean = false

    /** Firestore snapshot becomes the single source of truth for chat history. */
    fun showRemoteMessages(messages: List<ChatMessage>) {
        _state.update { it.copy(messages = messages, error = null) }
    }

    fun setListening(active: Boolean) {
        _state.update { it.copy(listening = active) }
    }

    init {
        refreshHealth()
    }

    fun refreshHealth() {
        val s = _state.value.settings
        viewModelScope.launch {
            if (s.connectionMode == "direct") {
                macReachable = false
                if (s.geminiApiKey.isNotBlank()) {
                    _state.update {
                        it.copy(
                            online = true,
                            status = "online · Standalone Gemini (${s.selectedModel})",
                            error = null,
                        )
                    }
                } else {
                    _state.update {
                        it.copy(
                            online = false,
                            status = "setup required · tap ⚙ for Gemini API key",
                            error = "Add your free Gemini API Key in ⚙ for Standalone Mode.",
                        )
                    }
                }
                return@launch
            }

            if (s.connectionMode == "auto" && s.geminiApiKey.isNotBlank()) {
                _state.update {
                    it.copy(
                        online = true,
                        status = "online · Standalone Gemini (${s.selectedModel})",
                        error = null,
                    )
                }
            }

            try {
                serverUrl = ApiClient.health(s.baseUrl, s.appKey, s.deviceLabel)
                macReachable = true
                _state.update { it.copy(online = true, status = "online · $serverUrl", error = null) }
            } catch (e: Exception) {
                macReachable = false
                if (s.connectionMode == "auto" && s.geminiApiKey.isNotBlank()) {
                    _state.update {
                        it.copy(
                            online = true,
                            status = "online · Standalone Gemini (${s.selectedModel})",
                            error = null,
                        )
                    }
                } else {
                    val isAuth = e.message == "Unauthorized"
                    val msg = when {
                        isAuth -> "Unauthorized — set App key from ~/.jarvis/personal_server.key or add a Gemini key in ⚙"
                        s.connectionMode == "auto" -> "No Mac server found & no Gemini key set — tap ⚙ to configure"
                        else -> e.message
                    }
                    _state.update {
                        it.copy(
                            online = false,
                            status = if (isAuth) "auth required · ${s.baseUrl}" else "offline · tap ⚙ to connect",
                            error = msg,
                        )
                    }
                }
            }
        }
    }

    fun send(text: String) {
        val prompt = text.trim()
        val cur = _state.value
        if (prompt.isEmpty() || cur.busy) return
        val s = cur.settings

        if (s.connectionMode == "direct" && s.geminiApiKey.isBlank()) {
            _state.update { it.copy(error = "Add your Gemini API Key in ⚙ Settings first.") }
            return
        }

        val userMsg = ChatMessage(nextId++, Role.USER, prompt)
        val afterUser = cur.messages + userMsg
        _state.update {
            it.copy(
                busy = true,
                listening = false,
                error = null,
                messages = afterUser,
            )
        }
        if (!clientWritesFirestore) prefs.saveMessages(afterUser)
        onLocalMessage?.invoke(userMsg)

        viewModelScope.launch {
            val useDirectGemini = when (s.connectionMode) {
                "direct" -> true
                "mac_server" -> false
                else -> s.geminiApiKey.isNotBlank() && !macReachable
            }

            if (s.connectionMode == "auto" && !macReachable && s.geminiApiKey.isBlank()) {
                // Re-probe Mac server briefly once in case user started it after app boot; otherwise prompt setup cleanly.
                val liveMac = runCatching { ApiClient.health(s.baseUrl, s.appKey, s.deviceLabel) }.isSuccess
                macReachable = liveMac
                if (!liveMac) {
                    val helpMsg = ChatMessage(
                        nextId++,
                        Role.JARVIS,
                        "Sir, tap ⚙ at top-right to paste a free Gemini API Key (works anywhere with no PC), or start JARVIS Personal Server on your Mac/PC and enter its URL."
                    )
                    val updated = _state.value.messages + helpMsg
                    _state.update { it.copy(busy = false, online = false, messages = updated) }
                    if (!clientWritesFirestore) prefs.saveMessages(updated)
                    return@launch
                }
            }

            try {
                val reply = if (useDirectGemini) {
                    ApiClient.geminiDirect(
                        apiKey = s.geminiApiKey,
                        prompt = prompt,
                        history = cur.messages,
                        model = s.selectedModel,
                        level = s.level,
                    )
                } else {
                    ApiClient.quick(
                        base = s.baseUrl,
                        prompt = prompt,
                        device = s.deviceLabel,
                        level = s.level,
                        key = s.appKey,
                        skipFirestorePush = clientWritesFirestore,
                    )
                }
                val replyMsg = ChatMessage(nextId++, Role.JARVIS, reply)
                val updated = _state.value.messages + replyMsg
                _state.update {
                    it.copy(
                        busy = false,
                        online = true,
                        status = if (useDirectGemini) "online · Standalone Gemini (${s.selectedModel})" else it.status,
                        messages = updated,
                    )
                }
                if (!clientWritesFirestore) prefs.saveMessages(updated)
                onLocalMessage?.invoke(replyMsg)
                if (s.speakReplies) _speak.tryEmit(reply)
            } catch (e: Exception) {
                val err = if (e.message == "Unauthorized")
                    "Sir, Mac server returned Unauthorized — open ⚙ and enter App key from ~/.jarvis/personal_server.key (or paste a Gemini API key for Standalone mode)."
                else "Sir: ${e.message}"
                val errMsg = ChatMessage(nextId++, Role.JARVIS, err)
                val updated = _state.value.messages + errMsg
                _state.update {
                    it.copy(
                        busy = false,
                        error = err,
                        messages = updated,
                    )
                }
                if (!clientWritesFirestore) prefs.saveMessages(updated)
                onLocalMessage?.invoke(errMsg)
            }
        }
    }

    fun updateSettings(new: ServerSettings) {
        prefs.save(new)
        _state.update { it.copy(settings = new) }
        refreshHealth()
    }

    fun clearChat() {
        val s = _state.value.settings
        prefs.clearMessages()
        viewModelScope.launch {
            runCatching { ApiClient.reset(s.baseUrl, s.deviceLabel, s.appKey) }
            _state.update { it.copy(messages = emptyList(), error = null) }
        }
    }
}
