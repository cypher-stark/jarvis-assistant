package com.starrk.jarvis

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import kotlinx.coroutines.launch
import java.util.Locale

class MainActivity : ComponentActivity() {
    private lateinit var vm: ChatViewModel
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var firestoreUnsub: (() -> Unit)? = null
    private var firestoreUid by mutableStateOf(FirestoreSync.currentUid())

    private val micPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) startListening() else Toast.makeText(this, "Mic permission needed for voice", Toast.LENGTH_SHORT).show()
    }

    private val googleSignIn = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        FirestoreSync.handleSignInResult(result.data) { ok, info ->
            Toast.makeText(
                this,
                if (ok) "Firestore sync on: $info" else "Google sign-in: $info",
                Toast.LENGTH_SHORT,
            ).show()
            firestoreUid = FirestoreSync.currentUid()
            vm.clientWritesFirestore = firestoreUid != null
            if (ok) attachFirestore() else detachFirestore()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        val prefs = AppPrefs(this)
        vm = ViewModelProvider(
            this,
            viewModelFactory { initializer { ChatViewModel(prefs) } }
        )[ChatViewModel::class.java]

        vm.onLocalMessage = { msg ->
            firestoreUid?.let { FirestoreSync.push(it, msg) }
        }
        vm.clientWritesFirestore = firestoreUid != null
        if (firestoreUid != null) attachFirestore()

        tts = TextToSpeech(this) { status -> ttsReady = status == TextToSpeech.SUCCESS }

        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                vm.speak.collect { reply ->
                    if (ttsReady) {
                        tts?.setLanguage(Locale.getDefault())
                        tts?.speak(reply, TextToSpeech.QUEUE_FLUSH, null, "jarvis_reply")
                    }
                }
            }
        }

        setContent {
            JarvisTheme {
                val ui by vm.state.collectAsState()
                ChatScreen(
                    vm = vm,
                    onMicClick = { onMicClicked() },
                    firestoreEnabled = FirestoreSync.enabled,
                    firestoreUid = firestoreUid,
                    onGoogleSignIn = {
                        FirestoreSync.signInIntent(this)?.let { googleSignIn.launch(it) }
                    },
                    onGoogleSignOut = {
                        FirestoreSync.signOut()
                        detachFirestore()
                        firestoreUid = null
                        vm.clientWritesFirestore = false
                        vm.clearChat()
                    },
                )
            }
        }
    }

    private fun attachFirestore() {
        firestoreUnsub?.invoke()
        val uid = FirestoreSync.currentUid() ?: return
        firestoreUnsub = FirestoreSync.observe(uid) { messages -> vm.showRemoteMessages(messages) }
    }

    private fun detachFirestore() {
        firestoreUnsub?.invoke()
        firestoreUnsub = null
    }

    private fun onMicClicked() {
        tts?.stop() // never let JARVIS talk over your next question
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            micPermission.launch(Manifest.permission.RECORD_AUDIO)
        } else {
            startListening()
        }
    }

    private fun startListening() {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            Toast.makeText(this, "Speech recognition not available on this device", Toast.LENGTH_SHORT).show()
            return
        }
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
                setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onError(error: Int) {
                        if (error != SpeechRecognizer.ERROR_NO_MATCH) {
                            Toast.makeText(this@MainActivity, "Mic error $error", Toast.LENGTH_SHORT).show()
                        }
                    }
                    override fun onResults(results: Bundle?) {
                        val heard = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                            ?.firstOrNull()
                        if (!heard.isNullOrBlank()) vm.send(heard)
                    }
                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
            }
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN")
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        }
        recognizer?.startListening(intent)
    }

    override fun onDestroy() {
        detachFirestore()
        recognizer?.destroy()
        recognizer = null
        tts?.stop()
        tts?.shutdown()
        tts = null
        super.onDestroy()
    }
}
