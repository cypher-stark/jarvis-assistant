package com.starrk.jarvis

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val JarvisOrange = Color(0xFFFF7B29)
val JarvisBg = Color(0xFF0B0F14)
val JarvisPanel = Color(0xFF121821)
val JarvisLine = Color(0xFF273142)
val JarvisText = Color(0xFFE6EDF3)
val JarvisMuted = Color(0xFF8B949E)

private val DarkScheme = darkColorScheme(
    primary = JarvisOrange,
    onPrimary = JarvisBg,
    secondary = Color(0xFFFFB066),
    background = JarvisBg,
    surface = JarvisPanel,
    surfaceVariant = Color(0xFF18202B),
    onBackground = JarvisText,
    onSurface = JarvisText,
    onSurfaceVariant = JarvisMuted,
    error = Color(0xFFF87171),
)

private val LightScheme = lightColorScheme(
    primary = JarvisOrange,
    onPrimary = Color.White,
    background = JarvisBg,
    surface = JarvisPanel,
    onBackground = JarvisText,
    onSurface = JarvisText,
)

@Composable
fun JarvisTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (isSystemInDarkTheme()) DarkScheme else LightScheme,
        content = content,
    )
}
