package com.starrk.jarvis

import android.app.Activity
import android.content.Intent
import com.google.android.gms.auth.api.signin.GoogleSignIn
import com.google.android.gms.auth.api.signin.GoogleSignInOptions
import com.google.android.gms.common.api.ApiException
import com.google.firebase.Firebase
import com.google.firebase.auth.FirebaseAuth
import com.google.firebase.auth.GoogleAuthProvider
import com.google.firebase.firestore.FieldValue
import com.google.firebase.firestore.firestore

/**
 * Optional Google AI Studio step 3: Google Sign-In + Firestore real-time sync.
 * Active only when android/app/google-services.json exists.
 * Collection layout: users/{uid}/messages/{autoId} {role, text, ts}
 * personal_server/firestore_sync.py uses the same layout for Mac ↔ Android sync.
 */
object FirestoreSync {
    const val enabled: Boolean = true
    private val auth: FirebaseAuth get() = FirebaseAuth.getInstance()
    private val db get() = Firebase.firestore

    fun currentUid(): String? = auth.currentUser?.uid

    fun signInIntent(activity: Activity): Intent? {
        val gso = GoogleSignInOptions.Builder(GoogleSignInOptions.DEFAULT_SIGN_IN)
            .requestIdToken(activity.getString(R.string.default_web_client_id))
            .requestEmail()
            .build()
        return GoogleSignIn.getClient(activity, gso).signInIntent
    }

    fun handleSignInResult(data: Intent?, onResult: (Boolean, String?) -> Unit) {
        val task = GoogleSignIn.getSignedInAccountFromIntent(data)
        try {
            val account = task.getResult(ApiException::class.java)
            val token = account.idToken
            if (token == null) {
                onResult(false, "No Google ID token")
                return
            }
            val credential = GoogleAuthProvider.getCredential(token, null)
            auth.signInWithCredential(credential)
                .addOnSuccessListener { onResult(true, it.user?.email) }
                .addOnFailureListener { onResult(false, it.message) }
        } catch (e: ApiException) {
            onResult(false, "Google sign-in error ${e.statusCode}")
        }
    }

    fun signOut() {
        auth.signOut()
    }

    fun push(uid: String, msg: ChatMessage) {
        db.collection("users").document(uid).collection("messages")
            .add(
                mapOf(
                    "role" to msg.role.name,
                    "text" to msg.text,
                    "ts" to FieldValue.serverTimestamp(),
                )
            )
    }

    fun observe(uid: String, onMessages: (List<ChatMessage>) -> Unit): () -> Unit {
        val reg = db.collection("users").document(uid).collection("messages")
            .orderBy("ts")
            .limit(100)
            .addSnapshotListener { snap, err ->
                if (err != null || snap == null) return@addSnapshotListener
                val list = snap.documents.mapNotNull { doc ->
                    val role = runCatching { Role.valueOf(doc.getString("role").orEmpty()) }.getOrNull()
                        ?: return@mapNotNull null
                    val text = doc.getString("text") ?: return@mapNotNull null
                    val id = doc.getTimestamp("ts")?.toMillis() ?: doc.id.hashCode().toLong()
                    ChatMessage(id, role, text, key = "fs_${doc.id}")
                }
                onMessages(list)
            }
        return { reg.remove() }
    }
}
