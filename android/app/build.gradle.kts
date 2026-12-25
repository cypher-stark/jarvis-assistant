import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Drop your real google-services.json into android/app/ to enable the optional
// Firebase Firestore + Google Sign-In sync layer (Google AI Studio roadmap step 3).
// Without it the app still builds and runs against personal_server directly.
val firebaseEnabled = file("google-services.json").exists()
if (firebaseEnabled) {
    apply(plugin = "com.google.gms.google-services")
    // The real firebase_strings.xml holds your personal Web Client ID and is gitignored.
    // On a fresh clone, copy the tracked template before the first build so R.string
    // .web_client_id always exists when google-services.json is dropped in. The template
    // lives outside res/ so AAPT2 never tries to compile it as a resource.
    tasks.register("ensureFirebaseStrings") {
        val template = file("src/firebase/firebase_strings.xml.example")
        val target = file("src/firebase/res/values/firebase_strings.xml")
        onlyIf { !target.exists() && template.exists() }
        doLast {
            target.parentFile.mkdirs()
            target.writeText(template.readText())
        }
    }
    tasks.matching { it.name.startsWith("pre") && it.name.endsWith("Build") }
        .configureEach { dependsOn("ensureFirebaseStrings") }
}

// Local-only auto-provisioning (android/local.properties is gitignored):
//   jarvis.server=http://<your-Mac-Tailscale-IP>:8765
//   jarvis.appKey=<contents of ~/.jarvis/personal_server.key>
// Nothing secret is ever committed or baked into a published build; a plain
// fresh clone falls back to the emulator address and an empty key.
val localProps = Properties().apply {
    val f = rootProject.file("local.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}
val localServer = localProps.getProperty("jarvis.server", "").trim().ifBlank { "http://10.0.2.2:8765" }
val localAppKey = localProps.getProperty("jarvis.appKey", "").trim()
    .replace("\\", "\\\\").replace("\"", "\\\"")

android {
    namespace = "com.starrk.jarvis"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.starrk.jarvis"
        minSdk = 26           // SpeechRecognizer + modern Compose
        targetSdk = 35
        versionCode = 2
        versionName = "1.1"
        buildConfigField("String", "DEFAULT_SERVER", "\"$localServer\"")
        buildConfigField("String", "DEFAULT_APP_KEY", "\"$localAppKey\"")
        buildConfigField("Boolean", "FIREBASE_ENABLED", firebaseEnabled.toString())
    }

    sourceSets {
        getByName("main") {
            java.srcDirs(
                "src/main/java",
                if (firebaseEnabled) "src/firebase/java" else "src/noFirebase/java",
            )
            if (firebaseEnabled) res.srcDirs("src/main/res", "src/firebase/res")
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    // OkHttp (timeouts / interceptor) + Retrofit (typed API) — Google AI Studio stack
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.retrofit2:retrofit:2.11.0")
    implementation("com.squareup.retrofit2:converter-gson:2.11.0")

    if (firebaseEnabled) {
        implementation(platform("com.google.firebase:firebase-bom:33.7.0"))
        implementation("com.google.firebase:firebase-firestore-ktx")
        implementation("com.google.firebase:firebase-auth-ktx")
        implementation("com.google.android.gms:play-services-auth:21.0.0")
    }

    debugImplementation("androidx.compose.ui:ui-tooling")
}
