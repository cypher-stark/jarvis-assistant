package com.starrk.jarvis

import android.app.Activity
import android.content.Intent

/** No-op build: personal_server history works with zero Firebase setup. */
object FirestoreSync {
    const val enabled: Boolean = false
    fun currentUid(): String? = null
    fun signInIntent(activity: Activity): Intent? = null
    fun handleSignInResult(data: Intent?, onResult: (Boolean, String?) -> Unit) {
        onResult(false, "Firebase not configured — drop google-services.json into android/app/")
    }
    fun signOut() {}
    fun push(uid: String, msg: ChatMessage) {}
    fun observe(uid: String, onMessages: (List<ChatMessage>) -> Unit): () -> Unit = {}
}
