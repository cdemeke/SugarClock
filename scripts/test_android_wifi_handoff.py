"""Run the real Android Join and Back actions with a delayed clock response.

Run python3 scripts/test_android_wifi_handoff.py with the Android build tools.
The actions are local functions in a composable. Compile them unchanged alongside
the existing JVM handoff fixture in a temporary project, without a device.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def actions(source):
    # The screen's local block functions end at the same indent as their signature.
    for signature in ("fun go(", "fun goBack()", "fun startJoin()", "suspend fun joinSelectedWiFi()"):
        start = source.index("    " + signature)
        end = source.index("\n    }", start)
        yield source[start:end + len("\n    }")]
    # The Join availability change in #195 factors out the SSID selection.
    for line in source.splitlines():
        if line.startswith("    fun targetSSID()"):
            yield line


FIXTURE = """
private class JoinScreen(val coordinator: ClockCoordinator, val scope: CoroutineScope) {
    var screen = OnboardingStep.WIFI
    val history = mutableListOf(OnboardingStep.ROOM)
    val embeddedWelcome = false
    var joinJob: Job? = null
    var joiningWiFi = false
    var wifiError = ""
    var wifiPassword = "example"
    var selectedSSID = "Cafe"
    var manualSSID = ""
    var chooseOtherNetwork = false
    var wifiEnterprise = false
    var wifiIdentity = ""
    var showWiFiPasswordSheet = false
    fun onCancel(): Nothing = error("Expected Back to return to the room step")
    fun stopAlarmPreview() {}
    fun stopBackgroundSourceSync() {}
    fun showToast(text: String) {}

    // Screen actions
}

@OptIn(ExperimentalCoroutinesApi::class)
class OnboardingBackTests {
    @Test fun backDuringVerificationDiscardsLateResultAndAllowsRetry() = runTest {
        val f = HandoffFixture(this)
        f.clock.connect("ble")
        val view = JoinScreen(f.clock, this)
        val blocked = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        f.beforeRead = { uri ->
            if (f.requests.size == 3 && uri.path == "/api/debug") {
                blocked.complete(Unit)
                // A socket can return its final identity response even after Back.
                withContext(NonCancellable) { release.await() }
            }
        }

        view.startJoin()
        val first = checkNotNull(view.joinJob)
        try {
            withTimeout(5_000) { blocked.await() }
            assertTrue(view.joiningWiFi)
            view.goBack()
        } finally {
            release.complete(Unit)
        }
        first.join()
        runCurrent()
        assertEquals(OnboardingStep.ROOM, view.screen)
        assertFalse(view.joiningWiFi)
        assertEquals("example", view.wifiPassword)
        assertEquals(ClockLink.Bluetooth, f.clock.state.value.activeLink)
        assertNull(f.clock.state.value.selected?.host)
        assertNull(f.clock.state.value.clocks.single().host)

        // On retry only the new address may be saved.
        f.target = alternate
        f.radio.success += "trial_detail" to "Connected. IP $alternate"
        view.go(OnboardingStep.WIFI)
        view.startJoin()
        checkNotNull(view.joinJob).join()
        assertEquals(OnboardingStep.SOURCE, view.screen)
        assertFalse(view.joiningWiFi)
        assertEquals("", view.wifiPassword)
        f.awaitReady()
        assertEquals(alternate, f.clock.state.value.clocks.single().host)
    }
}
"""


def run(project):
    shutil.copytree(ROOT / "android", project, ignore=shutil.ignore_patterns(
        "build", ".gradle", ".kotlin", "keystore.properties", "*.jks", "play-store-assets"))
    package = "java/com/sugarclock/companion"
    source = (project / "app/src/main" / package / "ui/screens/OnboardingScreen.kt").read_text()
    test = project / "app/src/test" / package / "core/WiFiHandoffTests.kt"
    imports = """import com.sugarclock.companion.ui.screens.OnboardingStep
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
"""
    code = test.read_text().replace("import ", imports + "import ", 1)
    test.write_text(code + FIXTURE.replace("    // Screen actions", "\n".join(actions(source))))
    subprocess.run(["./gradlew", ":app:testDebugUnitTest", "--tests", "*OnboardingBackTests"],
                   cwd=project, check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        run(Path(scratch) / "android")
