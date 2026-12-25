package com.starrk.jarvis

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(
    vm: ChatViewModel,
    onMicClick: () -> Unit,
    firestoreEnabled: Boolean = false,
    firestoreUid: String? = null,
    onGoogleSignIn: () -> Unit = {},
    onGoogleSignOut: () -> Unit = {},
) {
    val ui by vm.state.collectAsState()
    var input by remember { mutableStateOf("") }
    var showSettings by remember { mutableStateOf(false) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(JarvisBg)
            .statusBarsPadding()
            .navigationBarsPadding()
            .imePadding(),
    ) {
        // ── Header ──────────────────────────────────────────────────────────
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(JarvisPanel)
                .padding(horizontal = 14.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(9.dp)
                    .background(
                        color = if (ui.online) JarvisOrange else Color(0xFFEF4444),
                        shape = RoundedCornerShape(50),
                    )
            )
            Spacer(Modifier.width(10.dp))
            Text(
                "JARVIS.",
                color = JarvisOrange,
                fontSize = 18.sp,
                fontWeight = FontWeight.ExtraBold,
                letterSpacing = 1.2.sp,
            )
            Text(
                "PERSONAL",
                color = JarvisText,
                fontSize = 18.sp,
                fontWeight = FontWeight.ExtraBold,
                letterSpacing = 1.2.sp,
            )
            Spacer(Modifier.weight(1f))
            Text(
                if (ui.busy) "thinking…" else if (ui.online) "ONLINE" else "OFFLINE",
                color = JarvisMuted,
                fontFamily = FontFamily.Monospace,
                fontSize = 10.sp,
            )
            IconButton(onClick = { showSettings = true }) {
                Icon(Icons.Default.Settings, contentDescription = "Server settings", tint = JarvisOrange)
            }
        }

        // ── Messages (newest at the bottom) ────────────────────────────────
        LazyColumn(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .padding(horizontal = 12.dp),
            reverseLayout = true,
            verticalArrangement = Arrangement.spacedBy(10.dp),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 14.dp),
        ) {
            items(ui.messages.asReversed(), key = { it.key }) { msg ->
                val isUser = msg.role == Role.USER
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
                ) {
                    Card(
                        modifier = Modifier.fillMaxWidth(0.88f),
                        shape = RoundedCornerShape(14.dp),
                        colors = CardDefaults.cardColors(
                            containerColor = if (isUser) Color(0xFF23170F) else JarvisPanel,
                        ),
                        border = androidx.compose.foundation.BorderStroke(
                            1.dp,
                            if (isUser) Color(0xFF5B3419) else JarvisLine,
                        ),
                    ) {
                        Column(Modifier.padding(horizontal = 13.dp, vertical = 10.dp)) {
                            Text(
                                if (isUser) ui.settings.deviceLabel.uppercase() else "JARVIS",
                                color = JarvisOrange,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 10.sp,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.5.sp,
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(msg.text, color = JarvisText, fontSize = 15.sp, lineHeight = 21.sp)
                        }
                    }
                }
            }
        }

        // ── Thinking level + status ────────────────────────────────────────
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                ui.status,
                color = JarvisMuted,
                fontFamily = FontFamily.Monospace,
                fontSize = 10.sp,
                modifier = Modifier.weight(1f),
                maxLines = 1,
            )
            for ((value, label) in listOf("minimal" to "fast", "medium" to "balance", "high" to "deep")) {
                FilterChip(
                    selected = ui.settings.level == value,
                    onClick = { vm.updateSettings(ui.settings.copy(level = value)) },
                    label = { Text(label, fontSize = 11.sp) },
                    colors = FilterChipDefaults.filterChipColors(
                        selectedContainerColor = JarvisOrange,
                        selectedLabelColor = JarvisBg,
                        containerColor = JarvisPanel,
                        labelColor = JarvisMuted,
                    ),
                )
                Spacer(Modifier.width(4.dp))
            }
        }

        Spacer(Modifier.height(8.dp))

        // ── Input row ──────────────────────────────────────────────────────
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(JarvisPanel)
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = input,
                onValueChange = { input = it },
                placeholder = { Text("Ask JARVIS anything…", color = JarvisMuted) },
                modifier = Modifier.weight(1f),
                singleLine = true,
                shape = RoundedCornerShape(12.dp),
                colors = TextFieldDefaults.colors(
                    focusedTextColor = JarvisText,
                    unfocusedTextColor = JarvisText,
                    focusedContainerColor = JarvisBg,
                    unfocusedContainerColor = JarvisBg,
                    focusedIndicatorColor = JarvisOrange,
                    unfocusedIndicatorColor = JarvisLine,
                    cursorColor = JarvisOrange,
                ),
            )
            Spacer(Modifier.width(8.dp))
            IconButton(onClick = onMicClick) {
                Icon(Icons.Default.Mic, contentDescription = "Voice input", tint = JarvisOrange)
            }
            Button(
                onClick = {
                    vm.send(input)
                    input = ""
                },
                enabled = !ui.busy && input.isNotBlank(),
                colors = ButtonDefaults.buttonColors(containerColor = JarvisOrange, contentColor = JarvisBg),
                shape = RoundedCornerShape(10.dp),
            ) {
                Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Send", modifier = Modifier.size(18.dp))
            }
        }
    }

    if (showSettings) {
        SettingsDialog(
            current = ui.settings,
            firestoreEnabled = firestoreEnabled,
            firestoreUid = firestoreUid,
            onGoogleSignIn = onGoogleSignIn,
            onGoogleSignOut = onGoogleSignOut,
            onDismiss = { showSettings = false },
            onSave = {
                vm.updateSettings(it)
                showSettings = false
            },
            onClear = { vm.clearChat() },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SettingsDialog(
    current: ServerSettings,
    firestoreEnabled: Boolean,
    firestoreUid: String?,
    onGoogleSignIn: () -> Unit,
    onGoogleSignOut: () -> Unit,
    onDismiss: () -> Unit,
    onSave: (ServerSettings) -> Unit,
    onClear: () -> Unit,
) {
    var base by remember { mutableStateOf(current.baseUrl) }
    var device by remember { mutableStateOf(current.deviceLabel) }
    var key by remember { mutableStateOf(current.appKey) }
    var speak by remember { mutableStateOf(current.speakReplies) }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = JarvisPanel,
        title = { Text("PERSONAL SERVER", color = JarvisOrange, fontWeight = FontWeight.Bold) },
        text = {
            Column {
                Text(
                    "Direct connection — no pairing token. Run personal_server/server.py on your Mac.",
                    color = JarvisMuted,
                    fontSize = 12.sp,
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = base,
                    onValueChange = { base = it },
                    label = { Text("Server URL", color = JarvisMuted) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(6.dp))
                OutlinedTextField(
                    value = device,
                    onValueChange = { device = it },
                    label = { Text("Device label", color = JarvisMuted) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(6.dp))
                OutlinedTextField(
                    value = key,
                    onValueChange = { key = it },
                    label = { Text("App key (X-App-Key, auto-loaded if set at build)", color = JarvisMuted) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(6.dp))
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { speak = !speak },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    androidx.compose.material3.Checkbox(checked = speak, onCheckedChange = { speak = it })
                    Text("Speak replies aloud (TextToSpeech)", color = JarvisText, fontSize = 13.sp)
                }
                if (firestoreEnabled) {
                    androidx.compose.material3.HorizontalDivider(color = JarvisLine)
                    Spacer(Modifier.height(6.dp))
                    Text("FIRESTORE SYNC", color = JarvisOrange, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                    if (firestoreUid == null) {
                        TextButton(onClick = onGoogleSignIn) {
                            Text("Sign in with Google", color = JarvisOrange, fontSize = 13.sp)
                        }
                    } else {
                        Text("Synced · $firestoreUid", color = JarvisMuted, fontSize = 12.sp)
                        TextButton(onClick = onGoogleSignOut) {
                            Text("Sign out", color = Color(0xFFF87171), fontSize = 12.sp)
                        }
                    }
                }
                Spacer(Modifier.height(4.dp))
                TextButton(onClick = onClear) {
                    Text("Clear chat history on server", color = Color(0xFFF87171), fontSize = 12.sp)
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onSave(
                        current.copy(
                            baseUrl = base.trim().ifBlank { BuildConfig.DEFAULT_SERVER },
                            deviceLabel = device.trim().ifBlank { "Android" },
                            appKey = key.trim(),
                            speakReplies = speak,
                        )
                    )
                },
                colors = ButtonDefaults.buttonColors(containerColor = JarvisOrange, contentColor = JarvisBg),
            ) { Text("SAVE") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("CANCEL", color = JarvisMuted) } },
    )
}
