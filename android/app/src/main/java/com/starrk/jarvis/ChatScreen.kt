package com.starrk.jarvis

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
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
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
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

    val statusDotColor = when {
        ui.listening -> Color(0xFF4ADE80)
        ui.online -> JarvisOrange
        else -> Color(0xFFEF4444)
    }
    val headerStateText = when {
        ui.listening -> "LISTENING…"
        ui.busy -> "THINKING…"
        ui.online -> "ONLINE"
        else -> "SETUP"
    }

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
                    .background(color = statusDotColor, shape = RoundedCornerShape(50))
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
                headerStateText,
                color = if (ui.listening) Color(0xFF4ADE80) else JarvisMuted,
                fontFamily = FontFamily.Monospace,
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold,
            )
            IconButton(onClick = { showSettings = true }) {
                Icon(Icons.Default.Settings, contentDescription = "Settings", tint = JarvisOrange)
            }
        }

        // ── Messages or First-Run Onboarding Card ──────────────────────────
        if (ui.messages.isEmpty()) {
            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .padding(16.dp),
                contentAlignment = Alignment.Center,
            ) {
                WelcomeSetupCard(
                    online = ui.online,
                    status = ui.status,
                    onOpenSettings = { showSettings = true },
                    onQuickPrompt = { vm.send(it) },
                )
            }
        } else {
            LazyColumn(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp),
                reverseLayout = true,
                verticalArrangement = Arrangement.spacedBy(10.dp),
                contentPadding = PaddingValues(vertical = 14.dp),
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
                            border = BorderStroke(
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
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(
                    onSend = {
                        if (!ui.busy && input.isNotBlank()) {
                            vm.send(input)
                            input = ""
                        }
                    }
                ),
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
                Icon(
                    Icons.Default.Mic,
                    contentDescription = "Voice input",
                    tint = if (ui.listening) Color(0xFF4ADE80) else JarvisOrange,
                )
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

@Composable
private fun WelcomeSetupCard(
    online: Boolean,
    status: String,
    onOpenSettings: () -> Unit,
    onQuickPrompt: (String) -> Unit,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = JarvisPanel),
        border = BorderStroke(1.dp, if (online) Color(0xFF2B4A37) else Color(0xFF5B3419)),
    ) {
        Column(modifier = Modifier.padding(18.dp)) {
            Text(
                if (online) "JARVIS READY" else "QUICK SETUP (10 SECONDS)",
                color = if (online) Color(0xFF4ADE80) else JarvisOrange,
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                fontWeight = FontWeight.Bold,
                letterSpacing = 1.4.sp,
            )
            Spacer(Modifier.height(8.dp))
            if (online) {
                Text(
                    "Connected ($status). Type below or tap the Mic to speak.",
                    color = JarvisText,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                )
                Spacer(Modifier.height(12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(
                        onClick = { onQuickPrompt("Hey Jarvis, introduce yourself briefly.") },
                        border = BorderStroke(1.dp, JarvisLine),
                    ) {
                        Text("Say Hello", color = JarvisText, fontSize = 12.sp)
                    }
                    OutlinedButton(
                        onClick = { onQuickPrompt("Give me a 3-point study productivity plan for today.") },
                        border = BorderStroke(1.dp, JarvisLine),
                    ) {
                        Text("Study Plan", color = JarvisText, fontSize = 12.sp)
                    }
                }
            } else {
                Text(
                    "Use JARVIS on any phone in two ways:\n" +
                        "1) Standalone: paste a free Gemini API key (aistudio.google.com) — no PC needed.\n" +
                        "2) Mac/PC Brain: point Server URL to your Tailscale / LAN personal server.",
                    color = JarvisText,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                )
                Spacer(Modifier.height(14.dp))
                Button(
                    onClick = onOpenSettings,
                    colors = ButtonDefaults.buttonColors(containerColor = JarvisOrange, contentColor = JarvisBg),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Text("Configure API Key or Server (⚙)", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                }
            }
        }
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
    var geminiKey by remember { mutableStateOf(current.geminiApiKey) }
    var model by remember { mutableStateOf(current.selectedModel) }
    var mode by remember { mutableStateOf(current.connectionMode) }
    var showGeminiKey by remember { mutableStateOf(false) }
    var showAppKey by remember { mutableStateOf(false) }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = JarvisPanel,
        title = { Text("SETTINGS & CONNECTION", color = JarvisOrange, fontWeight = FontWeight.Bold) },
        text = {
            Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                Text(
                    "STANDALONE MODE (ANY PHONE)",
                    color = JarvisOrange,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    "Paste your own Gemini API key (free at aistudio.google.com) to run JARVIS anywhere without a Mac/PC.",
                    color = JarvisMuted,
                    fontSize = 11.sp,
                )
                Spacer(Modifier.height(6.dp))
                OutlinedTextField(
                    value = geminiKey,
                    onValueChange = { geminiKey = it },
                    label = { Text("Gemini API Key (stored locally only)", color = JarvisMuted) },
                    singleLine = true,
                    visualTransformation = if (showGeminiKey) VisualTransformation.None else PasswordVisualTransformation(),
                    trailingIcon = {
                        IconButton(onClick = { showGeminiKey = !showGeminiKey }) {
                            Icon(
                                if (showGeminiKey) Icons.Default.VisibilityOff else Icons.Default.Visibility,
                                contentDescription = "Toggle key visibility",
                                tint = JarvisMuted,
                            )
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(8.dp))
                Text("CONNECTION MODE", color = JarvisOrange, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    for ((value, label) in listOf(
                        "auto" to "Auto",
                        "direct" to "Standalone",
                        "mac_server" to "Mac Server"
                    )) {
                        FilterChip(
                            selected = mode == value,
                            onClick = { mode = value },
                            label = { Text(label, fontSize = 10.sp) },
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = JarvisOrange,
                                selectedLabelColor = JarvisBg,
                                containerColor = JarvisPanel,
                                labelColor = JarvisMuted,
                            ),
                        )
                    }
                }
                Spacer(Modifier.height(8.dp))
                Text("STANDALONE MODEL (AUTO-FALLBACK)", color = JarvisOrange, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    for (m in listOf("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro")) {
                        FilterChip(
                            selected = model == m,
                            onClick = { model = m },
                            label = { Text(m.replace("gemini-", ""), fontSize = 10.sp) },
                            colors = FilterChipDefaults.filterChipColors(
                                selectedContainerColor = JarvisOrange,
                                selectedLabelColor = JarvisBg,
                                containerColor = JarvisPanel,
                                labelColor = JarvisMuted,
                            ),
                        )
                    }
                }

                HorizontalDivider(modifier = Modifier.padding(vertical = 10.dp), color = JarvisLine)

                Text(
                    "PERSONAL MAC / PC SERVER (OPTIONAL)",
                    color = JarvisOrange,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    "Run personal_server/server.py for full Mac JARVIS tools & shared history.",
                    color = JarvisMuted,
                    fontSize = 11.sp,
                )
                Spacer(Modifier.height(6.dp))
                OutlinedTextField(
                    value = base,
                    onValueChange = { base = it },
                    label = { Text("Server URL (Tailscale or LAN IP:8765)", color = JarvisMuted) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = device,
                    onValueChange = { device = it },
                    label = { Text("Device label", color = JarvisMuted) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = key,
                    onValueChange = { key = it },
                    label = { Text("App key (X-App-Key, if server requires it)", color = JarvisMuted) },
                    singleLine = true,
                    visualTransformation = if (showAppKey) VisualTransformation.None else PasswordVisualTransformation(),
                    trailingIcon = {
                        IconButton(onClick = { showAppKey = !showAppKey }) {
                            Icon(
                                if (showAppKey) Icons.Default.VisibilityOff else Icons.Default.Visibility,
                                contentDescription = "Toggle key visibility",
                                tint = JarvisMuted,
                            )
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = speak, onCheckedChange = { speak = it })
                    Spacer(Modifier.width(8.dp))
                    Text("Speak replies aloud (TextToSpeech)", color = JarvisText, fontSize = 13.sp)
                }
                if (firestoreEnabled) {
                    HorizontalDivider(modifier = Modifier.padding(vertical = 8.dp), color = JarvisLine)
                    Spacer(Modifier.height(6.dp))
                    Text("FIRESTORE SYNC", color = JarvisOrange, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                    if (firestoreUid == null) {
                        TextButton(onClick = onGoogleSignIn) {
                            Text("Sign in with Google", color = JarvisOrange)
                        }
                    } else {
                        TextButton(onClick = onGoogleSignOut) {
                            Text("Sign out (UID ${firestoreUid.take(6)}…)", color = JarvisMuted)
                        }
                    }
                }
                Spacer(Modifier.height(4.dp))
                TextButton(onClick = onClear) {
                    Text("Clear chat history", color = Color(0xFFF87171), fontSize = 12.sp)
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onSave(
                        current.copy(
                            baseUrl = base.trim(),
                            deviceLabel = device.trim().ifBlank { "Android" },
                            appKey = key.trim(),
                            speakReplies = speak,
                            geminiApiKey = geminiKey.trim(),
                            selectedModel = model,
                            connectionMode = mode,
                        )
                    )
                },
                colors = ButtonDefaults.buttonColors(containerColor = JarvisOrange, contentColor = JarvisBg),
            ) { Text("Save") }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel", color = JarvisMuted) }
        },
    )
}
