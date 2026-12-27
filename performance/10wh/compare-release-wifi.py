"""Replay a Wi-Fi manager from v0.3.12 with synthetic radio events.

Run at the repo root. Uses the #221 simulation and Git objects only.
The merged manager is an experiment, never installed or flashed.
"""
from pathlib import Path
import re
from statistics import median
import subprocess
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args])


def prepare(root):
    for rev, files in [("411036ea", ["include", "src/wifi_manager.cpp"]),
                       ("17c59213", ["tests/wifi_stubs", "tests/test_wifi_reconnect.cpp"])]:
        subprocess.run(["tar", "-xf", "-"], cwd=root, check=True,
                       input=git("archive", rev, *files))

    # Provide the additional radio and reset APIs used by the release.
    stubs = root / "tests/wifi_stubs"
    (stubs / "esp_system.h").write_text("""
#define RTC_NOINIT_ATTR
enum { ESP_RST_SW=1 };
int esp_reset_reason() {return 0;}
struct Reboot {void restart(){sim_log("restart");}} ESP;
""")
    (stubs / "esp_bt.h").write_text("""
enum { ESP_BT_CONTROLLER_STATUS_IDLE=0 };
int esp_bt_controller_get_status() {return 0;}
""")
    with (stubs / "esp_wifi.h").open("a") as header:
        header.write("""
typedef int wifi_ps_type_t;
enum { WIFI_PS_MIN_MODEM=1, WIFI_PS_NONE=0, WIFI_MODE_STA=1, WIFI_OFF=0 };
int esp_wifi_get_ps(int* p){*p=0;return 0;}
int esp_wifi_set_ps(int){return 0;}
#define ESP_OK 0
""")
    for filename, anchor, method in [
        ("Arduino.h", "struct SerialStub {", "void flush(){}"),
        ("WiFi.h", "void mode(int m)", "void setSleep(int){}"),
    ]:
        path = stubs / filename
        lines = path.read_text().splitlines()
        where, = [i for i, line in enumerate(lines) if anchor in line]
        lines.insert(where + 1, "    " + method)
        path.write_text("\n".join(lines) + "\n")
    with (root / "tests/test_wifi_reconnect.cpp").open("a") as test:
        test.write("""
bool ble_is_active(){return ble_connected;}
bool ble_is_pairing_open(){return pairing_open;}
bool ota_is_busy(){return false;}
bool improv_is_active(){return false;}
""")
    return (root / "src/wifi_manager.cpp").read_text()


def combine(root):
    # Keep release recovery policy, #153's immediate retry and #221's extra looks.
    for rev, name in [("17c59213", "changes"), ("72a761a9", "base")]:
        (root / name).write_bytes(git("show", rev + ":src/wifi_manager.cpp"))
    merge = subprocess.run(["git", "merge-file", "-p", "--diff3", "changes", "base",
                            "src/wifi_manager.cpp"], cwd=root, capture_output=True, text=True)
    assert merge.returncode == 3, merge.stderr

    def resolve(conflict):
        changes, release = conflict.groups()
        if "retry_now =" in changes:
            return changes + release
        if "if (!attempt_is_extra)" in changes:
            return changes
        assert "switch (wifi_recovery_decide(rec))" in release
        return "    rec.retry_due = retry_due;\n" + release.replace(
            "start_attempt(p);", "start_attempt(p, retry_now);")

    merged, count = re.subn(
        r"^<<<<<<< changes\n(.*?)^\|{7} base\n.*?^=======\n(.*?)^>>>>>>> src/wifi_manager.cpp\n",
        resolve, merge.stdout, flags=re.M | re.S)
    assert count == 3
    merged = merged.replace("ble_pairing_open()", "ble_is_pairing_open()")
    # #252 hands control from a cancelled boot scan to the explicit trial.
    function = "static void trial_begin() {"
    assert merged.count(function) == 1
    return merged.replace(function, function + "\n    boot_connect_pending = false;")


def build(root, source):
    (root / "src/wifi_manager.cpp").write_text(source)
    subprocess.run(["c++", "-std=c++17", "-O2", "-Itests/wifi_stubs", "-Iinclude", "-Isrc",
                    "tests/test_wifi_reconnect.cpp", "-o", "wifi"], cwd=root, check=True)

    def simulate(steps, event):
        log = subprocess.check_output(["./wifi", *steps], cwd=root, text=True)
        return [int(line.split()[0]) for line in log.split("mark")[-1].strip().splitlines()
                if line.split()[1] == event]

    return simulate


def trial_recovery(root, release):
    # Isolate #252 from any changes to the retry schedule.
    begin = "static void trial_begin() {"
    assert release.count(begin) == 1
    fixed = release.replace(begin, begin + "\n    boot_connect_pending = false;")
    for name, source in [("v0.3.12", release), ("#252 only", fixed)]:
        simulate = build(root, source)
        for ssid in ["HomeNet", "MissingNet"]:
            recovered = []
            for offset in range(0, 1601, 20):
                trial = ["boot", f"run:{offset}", f"trial:{ssid}", "run:60000",
                         "drop", "run:60000", "mark", "drop", "run:300000"]
                if simulate(trial, "connected"):
                    recovered.append(offset)
            print(name, ssid, "recovered", len(recovered), "of 81, first offset", min(recovered))
            assert recovered == list(range(1300 if name == "v0.3.12" else 0, 1601, 20))


def measure(root, name, source):
    simulate = build(root, source)
    # Spend the core's built-in first retry before measuring another drop.
    boot = ["boot", "run:60000", "drop", "run:60000", "mark"]
    ready, = simulate(boot + ["drop", "run:60000"], "connected")
    print(name, "second reconnect (ms)", ready)
    for low, high in [(10, 115), (125, 180)]:
        times = []
        for seconds in range(low, high + 1):
            down = seconds * 1000
            times_back = simulate(boot + ["router:0", f"run:{down}", "router:1", "run:120000"],
                                  "connected")
            times.append(times_back[0] - down)
        print(low, high, "seconds offline, median recovery (ms)", median(times))

    for offset in [0, 100, 300, 750, 1200, 1500]:
        trial = ["boot", f"run:{offset}", "trial:HomeNet", "run:60000", "drop", "run:60000", "mark"]
        print("trial", offset, "reconnect", simulate(trial + ["drop", "run:300000"], "connected"),
              "portal", simulate(trial + ["router:0", "run:300000"], "portal_up"))
    outage = boot + ["router:0", "run:900000"]
    print("portal closes", simulate(outage, "portal_down"))
    print("portal opens", simulate(outage, "portal_up"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        release = prepare(root)
        combined = combine(root)
        trial_recovery(root, release)
        measure(root, "v0.3.12", release)
        measure(root, "Combined", combined)
        measure(root, "Guarded", combined.replace(
            "bool radio_needed = portal_up", "bool radio_needed = clean_sta_attempt_active || portal_up"))
