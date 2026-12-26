"""Exercise the actual onboarding actions without a radio, UI runtime or live clock.

Run with python3 scripts/test_wifi_join.py [ios|android]. Requires the usual Swift
and/or Android build tools. Compile the view methods unchanged in temporary copies
of the existing test fixtures so the application targets stay out of core tests.
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def method(source, signature):
    start = source.index("    " + signature)
    end = "\n    }"
    return source[start:source.index(end, start) + len(end)]


def ios(project):
    app = ROOT / "ios/SugarClock"
    source = (app / "App/OnboardingFlowView.swift").read_text()
    shutil.copytree(app / "Core", project / "SugarClock/Core")
    shutil.copytree(ROOT / "ios/Tests", project / "Tests")
    shutil.copy(ROOT / "ios/Package.swift", project)
    test = project / "Tests/ClockSessionTests.swift"
    with test.open("a") as out:
        out.write("""
import SwiftUI
@MainActor private final class JoinFixture {
    let model:ClockModel
    init(_ model:ClockModel) {self.model=model}
    var chooseOtherNetwork=false, manualSSID="", selectedSSID="Cafe", joiningWiFi=false
    var wifiError="", wifiEnterprise=false, wifiPassword="", wifiIdentity="", showWiFiPasswordSheet=false
    enum Step {case source}
    func go(to:Step) {XCTFail("Unexpected join")}
    func showToast(_ text:String) {}
""" + method(source, "private var targetSSID:") + "\n" +
                  method(source, "private func joinSelectedWiFi()") + """
    func join() async {await joinSelectedWiFi()}
}

extension ClockSessionTests {
    func testOnboardingJoinAction() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        defer {model.suspend()}
        let view=JoinFixture(model)
        model.status=["trial":"failed","trial_detail":"Previous error"]
        radio.operations=[]
        radio.holdScan=true
        let scan=Task {await model.scanWiFi(pollDelay:0)}
        await settle {radio.waiting != nil}
        await view.join()
        XCTAssertEqual(radio.operations,["wifi.scan"])
        XCTAssertEqual(view.wifiError,"")
        XCTAssertFalse(view.joiningWiFi)
        radio.waiting?.resume();radio.waiting=nil
        _=await scan.value
        radio.rejectWiFiTrial=true
        view.wifiPassword="incorrect"
        await view.join()
        XCTAssertEqual(view.wifiError,"wrong_password")
        XCTAssertEqual(view.wifiPassword,"incorrect")
        XCTAssertEqual(radio.operations,["wifi.scan","wifi.results","wifi.results","wifi.trial"])

        radio.rejectWiFiTrial=false
        radio.operations=[]
        let pending=Task {await view.join()}
        await settle {radio.operations.last=="status.get"}
        await view.join()
        pending.cancel()
        await pending.value
        XCTAssertFalse(view.joiningWiFi)
        XCTAssertEqual(view.wifiError,"")
        XCTAssertEqual(view.wifiPassword,"incorrect")
        XCTAssertEqual(radio.operations,["wifi.trial","settings.get","status.get"])
    }
}
""")
    subprocess.run(["swift", "test", "--filter", "testOnboardingJoinAction"], cwd=project, check=True)


def android(project):
    shutil.copytree(ROOT / "android", project, ignore=shutil.ignore_patterns(
        "build", ".gradle", ".kotlin", "keystore.properties", "*.jks", "play-store-assets"))
    package = "java/com/sugarclock/companion"
    source = (project / "app/src/main" / package / "ui/screens/OnboardingScreen.kt").read_text()
    test = project / "app/src/test" / package / "core/LocalNetworkAndCoordinatorTests.kt"
    marker = "class LocalNetworkAndCoordinatorTests {"
    target = next(line for line in source.splitlines() if line.startswith("    fun targetSSID()"))
    fixture = """
    private enum class OnboardingStep { SOURCE }
    private class JoinFixture(val coordinator: ClockCoordinator) {
        var chooseOtherNetwork=false; var manualSSID=""; var selectedSSID="Cafe"; var joiningWiFi=false
        var wifiError=""; var wifiEnterprise=false; var wifiPassword=""; var wifiIdentity=""
        var showWiFiPasswordSheet=false
        fun go(step: OnboardingStep) = fail("Unexpected join")
        fun showToast(text: String) {}
""" + target + "\n" + method(source, "suspend fun joinSelectedWiFi()") + """
    }

    @Test fun testOnboardingJoinAction() = runTest {
        var reject = true
        val (clock, http) = wifiFixture {
            if (reject) LocalHttpResponse(400, "{\\"error\\":\\"wrong_password\\"}".toByteArray())
            else LocalHttpResponse(200, "{}".toByteArray())
        }
        val view = JoinFixture(clock)
        val scan = launch { assertTrue(clock.scanWiFi()) }
        testScheduler.runCurrent()
        assertEquals("failed", clock.state.value.status["trial"])
        val count = http.requests.size
        view.joinSelectedWiFi()
        assertEquals(count, http.requests.size)
        assertEquals("", view.wifiError)
        assertFalse(view.joiningWiFi)
        scan.join()
        view.wifiPassword = "incorrect"
        view.joinSelectedWiFi()
        assertEquals("wrong_password", view.wifiError)
        assertEquals("incorrect", view.wifiPassword)
        assertEquals(1, http.requests.count { it.url.endsWith("/api/wifi/connect") })
        reject = false
        val pending = launch { view.joinSelectedWiFi() }
        testScheduler.runCurrent()
        assertTrue(view.joiningWiFi)
        val beforeCancel = http.requests.size
        view.joinSelectedWiFi()
        pending.cancel()
        pending.join()
        assertFalse(view.joiningWiFi)
        assertEquals("", view.wifiError)
        assertEquals("incorrect", view.wifiPassword)
        assertEquals(beforeCancel, http.requests.size)
        clock.suspend()
    }
"""
    code = test.read_text()
    assert marker in code
    test.write_text(code.replace(marker, marker + fixture).replace(
        "import kotlinx.coroutines.launch", "import kotlinx.coroutines.launch\nimport kotlinx.coroutines.delay"))
    subprocess.run(["./gradlew", ":app:testDebugUnitTest", "--tests", "*testOnboardingJoinAction"],
                   cwd=project, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", nargs="?", choices=["ios", "android"])
    args = parser.parse_args()
    for run in (ios, android):
        if args.platform in (None, run.__name__):
            with tempfile.TemporaryDirectory() as scratch:
                run(Path(scratch) / "project")
