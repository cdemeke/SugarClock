"""Measure Bluetooth metadata freshness after suspension or during a save."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "ble-age.json"


def replace(text, pattern, value):
    assert text.count(pattern) == 1, pattern
    return text.replace(pattern, value)


def ios(root):
    stub = (
        (root / "ios/Tests/ClockSessionTests.swift")
        .read_text()
        .split("private final class FailingLocalSettingsStore")[0]
    )
    stub = replace(
        stub, "@testable import SugarClockCore", "import Foundation"
    ).replace("import XCTest", "")
    write = "func write(_ packet:Data) async throws {"
    read = "func read() async throws -> Data {"
    delay = "\n        try await Task.sleep(for:.milliseconds(delayMs))"
    stub = replace(
        stub,
        write,
        "var delayMs=10\n    var payload:[String:Any]=[:]\n    " + write + delay,
    )
    stub = replace(stub, read, read + delay)
    marker = "response=try JSONSerialization.data(withJSONObject:reply)"
    stub = replace(
        stub, marker, 'if op=="status.get" {reply["status"]=payload}\n        ' + marker
    )
    driver = root / ("BluetoothOverlap.swift" if overlap else "BluetoothAge.swift")
    driver.write_text(stub + "\n" + (HERE / driver.name).read_text())
    binary = root / "measure"
    subprocess.run(
        [
            "swiftc",
            "-whole-module-optimization",
            *sorted((root / "ios/SugarClock/Core").glob("*.swift")),
            driver,
            "-o",
            binary,
        ],
        check=True,
    )
    subprocess.run([binary, FIXTURE], check=True)


def android(root):
    folder = root / "android"
    tests = folder / "app/src/test"
    package = tests / "java/com/sugarclock/companion/core"
    stub = (
        (package / "ResumeStatusTests.kt")
        .read_text()
        .split("class ResumeStatusTests")[0]
    )
    stub = stub.replace("ResumeRadio", "AgeRadio")
    marker = "override suspend fun write(packet: ByteArray) {"
    stub = replace(
        stub,
        marker,
        """var delayMs = 10L
    val payload = JsonCodec.decodeObject(java.io.File("src/test/resources/ble-age.json").readText())
    """
        + marker
        + "\n        delay(delayMs)",
    )
    read = "override suspend fun read(): ByteArray {"
    stub = replace(stub, read, read + "\n        delay(delayMs)")
    stub = replace(
        stub,
        'reply["status"] = mapOf("data_age_ms" to age)',
        'reply["status"] = payload + ("data_age_ms" to age)',
    )
    (tests / "resources").mkdir(exist_ok=True)
    shutil.copyfile(FIXTURE, tests / "resources" / FIXTURE.name)
    if overlap:
        original = '"settings.get" -> reply["settings"] = mapOf("brightness" to 77)'
        if '"settings.patch" ->' in stub:
            original = stub[stub.index('"settings.patch" ->') : stub.index('"status.get" ->')].rstrip()
        stub = replace(
            stub,
            original,
            """"settings.patch" -> reply["saved"] = true
            "settings.get" -> {
                reply["saved"] = true
                reply["settings"] = mapOf(
                    "brightness" to if ("settings.patch" in operations) 66 else 77,
                    "padding" to "x".repeat(1850)
                )
            }""",
        )
    driver = (
        HERE / ("BluetoothOverlap.kt.in" if overlap else "BluetoothAge.kt.in")
    ).read_text()
    if (
        "private val elapsedMs:"
        in (
            folder
            / "app/src/main/java/com/sugarclock/companion/core/ClockCoordinator.kt"
        ).read_text()
    ):
        driver = replace(
            driver,
            "nowMs = { testScheduler.currentTime }",
            "nowMs = { testScheduler.currentTime }, elapsedMs = { testScheduler.currentTime }",
        )
    (package / "BluetoothAge.kt").write_text(stub + driver)
    subprocess.run(
        [
            "bash",
            "gradlew",
            "--max-workers",
            "2",
            ":app:testDebugUnitTest",
            "--tests",
            "*BluetoothAge",
        ],
        cwd=folder,
        check=True,
    )
    report = next(
        (folder / "app/build/test-results/testDebugUnitTest").glob("*BluetoothAge.xml")
    )
    for line in report.read_text().splitlines():
        if "AGE " in line:
            print("AGE", line.split("AGE ")[1].split("]]>")[0])


overlap = sys.argv[1:2] == ["--overlap"]
if overlap:
    del sys.argv[1]
if len(sys.argv) < 3 or sys.argv[1] not in ("ios", "android"):
    sys.exit(
        "Pass ios or android followed by one or more revisions or checkout directories"
    )
platform = sys.argv[1]
files = (
    ["ios/SugarClock/Core", "ios/Tests"]
    if platform == "ios"
    else ["android", "protocol", "VERSION"]
)
for source in sys.argv[2:]:
    print(source, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if Path(source).is_dir():
            for item in files:
                path = Path(source) / item
                if path.is_dir():
                    shutil.copytree(
                        path,
                        root / item,
                        ignore=shutil.ignore_patterns(".gradle", ".kotlin", "build"),
                    )
                else:
                    shutil.copyfile(path, root / item)
        else:
            commit = subprocess.check_output(
                ["git", "rev-parse", "--verify", source + "^{commit}"], text=True
            ).strip()
            archive = subprocess.check_output(["git", "archive", commit, *files])
            subprocess.run(["tar", "-xf", "-", "-C", tmp], input=archive, check=True)
        (ios if platform == "ios" else android)(root)
