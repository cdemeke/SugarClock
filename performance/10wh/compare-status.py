"""Run production Swift clients over HTTP against the same local synthetic clock."""

import asyncio
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

DRIVER = Path(__file__).resolve().with_name("StatusBench.swift")


def compile_client(revision, folder):
    archive = subprocess.check_output(["git", "archive", revision, "ios/SugarClock/Core"])
    subprocess.run(["tar", "-xf", "-", "-C", folder], input=archive, check=True)
    sources = sorted((folder / "ios/SugarClock/Core").glob("*.swift"))
    binary = folder / "status"
    subprocess.run(["swiftc", "-O", "-whole-module-optimization", *sources, DRIVER, "-o", binary], check=True)
    return binary


def reply(fixture, path, compact, mode):
    clock = json.loads(fixture)
    snapshot = clock.pop("companion")
    if mode == "wrong":
        snapshot["mac"] = "01:02:03:04:05:06"
    if compact and mode != "legacy":
        return dict(clock, companion=snapshot)
    wifi = snapshot["wifi"]
    wifi["ssid"] = "lab" if wifi.pop("network_saved") else ""
    return {
        "/api/status": clock,
        "/api/debug": {"mac": snapshot["mac"]},
        "/api/wifi/status": wifi,
        "/api/config": {"configuration_saved": snapshot["configuration_saved"]},
        "/api/ota/status": snapshot["ota"],
        "/api/test/glucose/result": snapshot["glucose_result"],
    }[path]


async def measure(binary, fixture, delay, mode, optimized, reference):
    paths = []

    async def handle(reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            method, path, _ = raw.split(b"\r\n")[0].decode().split()
            assert method == "GET"
            paths.append(path)
            await asyncio.sleep(delay / 1000)
            if mode == "drop":
                return
            compact = b"\r\nx-sugarclock-status: 1\r\n" in raw.lower()
            body = json.dumps(reply(fixture, path, compact, mode), separators=(",", ":")).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nCache-Control: no-store\r\n"
                         b"Connection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            await writer.drain()
        finally:
            writer.close()

    count = 1 if mode in ("wrong", "drop") else 5
    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        proc = await asyncio.create_subprocess_exec(binary, str(port), str(count), stdout=asyncio.subprocess.PIPE)
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), 30)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    lines = output.decode().splitlines()
    assert proc.returncode == 0 and len(lines) == count and paths
    if mode in ("wrong", "drop"):
        assert lines[0].startswith("rejected ") and (not optimized or set(paths) == {"/api/status"})
        print(mode, "rejected", len(paths), "HTTP attempts")
        return reference

    expected = 1 if optimized and mode != "legacy" else 11
    assert len(paths) == count * expected
    times = []
    for line in lines:
        elapsed, data = line.split(" ", 1)
        times.append(float(elapsed))
        status = json.loads(data)
        if reference is None:
            reference = status
        assert status == reference and status["glucose"] == 112 and status["data_age_ms"] == 3000
        assert status["configuration_saved"] is False and status["ota"]["request_pending"] is True
    print(mode, delay, "ms/GET,", expected, "GETs,", round(statistics.median(times), 2), "ms median")
    return reference


async def main(before, after):
    fixture = subprocess.check_output(["git", "show", after + ":protocol/fixtures/companion-status.json"])
    reference = None
    for optimized, revision in enumerate([before, after]):
        with tempfile.TemporaryDirectory() as folder:
            binary = compile_client(revision, Path(folder))
            print(revision[:8])
            for delay, mode in [(10, "ok"), (100, "ok"), (0, "legacy"), (0, "wrong"), (0, "drop")]:
                reference = await measure(binary, fixture, delay, mode, optimized, reference)


if __name__ == "__main__":
    asyncio.run(main(*(sys.argv[1:] or ["72a761a9", "f9096414"])))
