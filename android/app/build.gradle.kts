import java.io.File
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val keystoreProperties = Properties().apply {
    val propsFile = rootProject.file("keystore.properties")
    if (propsFile.isFile) {
        propsFile.inputStream().use { load(it) }
    }
}

fun signingProp(propName: String, envName: String): String? =
    keystoreProperties.getProperty(propName)?.trim()?.takeIf { it.isNotEmpty() }
        ?: System.getenv(envName)?.trim()?.takeIf { it.isNotEmpty() }

val releaseStoreFilePath = signingProp("storeFile", "SUGARCLOCK_UPLOAD_STORE_FILE")
val releaseStorePassword = signingProp("storePassword", "SUGARCLOCK_UPLOAD_STORE_PASSWORD")
val releaseKeyAlias = signingProp("keyAlias", "SUGARCLOCK_UPLOAD_KEY_ALIAS")
val releaseKeyPassword = signingProp("keyPassword", "SUGARCLOCK_UPLOAD_KEY_PASSWORD")

val releaseStoreFile: File? = releaseStoreFilePath?.let { raw ->
    val expanded = if (raw.startsWith("~/")) {
        System.getProperty("user.home") + raw.removePrefix("~")
    } else {
        raw
    }
    val candidate = File(expanded)
    if (candidate.isAbsolute) candidate else rootProject.file(expanded)
}

val hasReleaseSigning = releaseStoreFile != null &&
    releaseStoreFile.isFile &&
    releaseStorePassword != null &&
    releaseKeyAlias != null &&
    releaseKeyPassword != null

val releaseBundleTaskNames = setOf(
    "bundleRelease",
    "packageReleaseBundle",
    "signReleaseBundle",
    "publishReleaseBundle",
)

gradle.taskGraph.whenReady {
    val buildingReleaseBundle = allTasks.any { task ->
        task.project == project && task.name in releaseBundleTaskNames
    }
    if (buildingReleaseBundle && !hasReleaseSigning) {
        throw GradleException(
            "Play Store release bundles require release signing. Configure android/keystore.properties " +
                "(storeFile, storePassword, keyAlias, keyPassword) or SUGARCLOCK_UPLOAD_* environment variables."
        )
    }
}

android {
    namespace = "com.sugarclock.companion"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.sugarclock.companion"
        minSdk = 26
        targetSdk = 36
        versionCode = 49
        versionName = "1.0.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                storeFile = releaseStoreFile
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            signingConfig = if (hasReleaseSigning) {
                signingConfigs.getByName("release")
            } else {
                // Local sideload-ready fallback when no release keystore is configured
                signingConfigs.getByName("debug")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlin {
        compilerOptions {
            jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2025.09.01")
    implementation(composeBom)
    androidTestImplementation(composeBom)

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.core:core-splashscreen:1.0.1")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")

    debugImplementation("androidx.compose.ui:ui-tooling")
    debugImplementation("androidx.compose.ui:ui-test-manifest")

    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    androidTestImplementation("androidx.test:runner:1.7.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
    testImplementation("org.json:json:20240303")
}
