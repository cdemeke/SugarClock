"""Replay a due glucose poll after a phone stops sending a Bluetooth request."""

from pathlib import Path
import subprocess
import sys
import tempfile


def measure(revision):
    def read(name):
        return subprocess.check_output(["git", "show", f"{revision}:{name}"], text=True)

    manager = read("src/ble_manager.cpp")
    lease = manager[manager.index("bool ble_acquire_network()"):manager.index("void ble_loop()")]
    idle = next(line for line in manager.splitlines()
                if "if(ble_is_connected()" in line and "disconnect();" in line)
    client = read("src/http_client.cpp")
    poll = client[client.index("void http_loop()"):client.index("GlucoseReading http_get_reading()")]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        for name in ("ble_protocol.h", "ble_memory_policy.h"):
            (path / name).write_text(read("include/" + name))
        (path / "lease.inc").write_text(lease)
        (path / "idle.inc").write_text(idle + "\n")
        (path / "poll.inc").write_text(poll)
        source = Path(__file__).resolve().with_name("ble-poll.cpp")
        for profile in (0, 1):
            print(f"{revision} coexist={profile}", flush=True)
            subprocess.run([
                "c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2",
                f"-DSUGARCLOCK_BLE_COEXIST_TEST={profile}", "-I", tmp,
                source, "-o", path / "replay",
            ], check=True)
            subprocess.run([path / "replay"], check=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: python3 performance/10wh/compare-ble.py BASE HEAD")
    for rev in sys.argv[1:]:
        measure(rev)
