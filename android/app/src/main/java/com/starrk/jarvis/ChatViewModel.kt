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
    val online: Boolean = false,
    val status: String = "connecting…",
    val settings: ServerSettings = ServerSettings(),
    val error: String? = null,
)

class ChatViewModel(private val prefs: AppPrefs) : ViewModel() {
    private val _state = MutableStateFlow(UiState(settings = prefs.load()))
    val state: StateFlow<UiState> = _state.asStateFlow()

    /** Emits every assistant reply so MainActivity can speak it with TextToSpeech. */
    private val _speak = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val speak: SharedFlow<String> = _speak.asSharedFlow()

    private var nextId = 1L
    private var serverUrl = ""

    /** Set by MainActivity to mirror local messages into Firestore when enabled. */
    var onLocalMessage: ((ChatMessage) -> Unit)? = null
    /** True when Android is signed into Firestore and pushes turns itself. */
    var clientWritesFirestore: Boolean = false

    /** Firestore snapshot becomes the single source of truth for chat history. */
    fun showRemoteMessages(messages: List<ChatMessage>) {
        _state.update { it.copy(messages = messages, error = null) }
    }

    init {
        refreshHealth()
    }

    fun refreshHealth() {
        val s = _state.value.settings
        viewModelScope.launch {
            try {
                serverUrl = ApiClient.health(s.baseUrl, s.appKey)
                _state.update { it.copy(online = true, status = "online · $serverUrl", error = null) }
            } catch (e: Exception) {
                val msg = if (e.message == "Unauthorized")
                    "Unauthorized — open ⚙ and set App key from ~/.jarvis/personal_server.key"
                else e.message
                _state.update {
                    it.copy(
                        online = false,
                        status = if (e.message == "Unauthorized") "auth required · ${s.baseUrl}" else "offline · ${s.baseUrl}",
                        error = msg,
                    )
                }
            }
        }
    }

    fun send(text: String) {
        val prompt = text.trim()
        val cur = _state.value
        if (prompt.isEmpty() || cur.busy) return
        val userMsg = ChatMessage(nextId++, Role.USER, prompt)
        _state.update {
            it.copy(
                busy = true,
                error = null,
                messages = it.messages + userMsg,
            )
        }
        onLocalMessage?.invoke(userMsg)
        viewModelScope.launch {
            try {
                val reply = ApiClient.quick(
                    base = cur.settings.baseUrl,
                    prompt = prompt,
                    device = cur.settings.deviceLabel,
                    level = cur.settings.level,
                    key = cur.settings.appKey,
                    skipFirestorePush = clientWritesFirestore,
                )
                val replyMsg = ChatMessage(nextId++, Role.JARVIS, reply)
                _state.update {
                    it.copy(
                        busy = false,
                        online = true,
                        messages = it.messages + replyMsg,
                    )
                }
                onLocalMessage?.invoke(replyMsg)
                if (cur.settings.speakReplies) _speak.tryEmit(reply)
            } catch (e: Exception) {
                val err = if (e.message == "Unauthorized")
                    "Sir, server error: Unauthorized — open ⚙ and set the App key from ~/.jarvis/personal_server.key"
                else "Sir, server error: ${e.message}"
                val errMsg = ChatMessage(nextId++, Role.JARVIS, err)
                _state.update {
                    it.copy(
                        busy = false,
                        error = err,
                        messages = it.messages + errMsg,
                    )
                }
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
        viewModelScope.launch {
            runCatching { ApiClient.reset(s.baseUrl, s.deviceLabel, s.appKey) }
            _state.update { it.copy(messages = emptyList(), error = null) }
        }
    }
}
