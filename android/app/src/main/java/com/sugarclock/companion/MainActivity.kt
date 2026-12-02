package com.sugarclock.companion

import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import com.sugarclock.companion.core.AndroidBluetoothTransport
import com.sugarclock.companion.core.AndroidKeystoreLocalSettingsStore
import com.sugarclock.companion.core.AndroidPreferencesStore
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.LocalClockNetwork
import com.sugarclock.companion.ui.AppRoute
import com.sugarclock.companion.ui.PreviewFixture
import com.sugarclock.companion.ui.SugarClockRoot
import com.sugarclock.companion.ui.components.SugarClockTheme

class MainActivity : ComponentActivity() {
    private var bluetoothTransport: AndroidBluetoothTransport? = null
    private lateinit var coordinator: ClockCoordinator
    private var previewRoute: AppRoute? = null
    private var forcedDarkMode: Boolean? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        installSplashScreen()
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT),
        )

        val requestedPreview = if (BuildConfig.DEBUG) intent?.getStringExtra("sugarclock_preview") else null
        if (BuildConfig.DEBUG && intent?.hasExtra("sugarclock_dark") == true) {
            forcedDarkMode = intent.getBooleanExtra("sugarclock_dark", false)
        }
        val preview = PreviewFixture.buildIfRequested(requestedPreview)
        if (preview != null) {
            coordinator = preview.first
            previewRoute = preview.second
        } else {
            val bt = AndroidBluetoothTransport(applicationContext, enableRadio = true)
            bluetoothTransport = bt
            coordinator = ClockCoordinator(
                transport = bt,
                localNetwork = LocalClockNetwork(),
                preferences = AndroidPreferencesStore(applicationContext),
                localSettingsStore = AndroidKeystoreLocalSettingsStore(applicationContext),
                loadSaved = true,
            )
        }

        setContent {
            val dark = forcedDarkMode ?: isSystemInDarkTheme()
            SugarClockTheme(darkTheme = dark) {
                SugarClockRoot(
                    coordinator = coordinator,
                    initialPreviewRoute = previewRoute,
                )
            }
        }
    }

    override fun onStart() {
        super.onStart()
        if (previewRoute == null) {
            coordinator.resume()
        }
    }

    override fun onStop() {
        super.onStop()
        // Matches ForegroundSessionPhase: only disconnect on background/stop,
        // NOT on onPause (which fires when Android shows its Bluetooth pairing dialog!).
        if (previewRoute == null) {
            coordinator.suspend()
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        bluetoothTransport?.release()
    }
}
