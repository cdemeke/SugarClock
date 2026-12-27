"""Time opening a saved clock with URLSession and an isolated loopback server on macOS."""

import asyncio
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

DRIVER = Path(__file__).resolve().with_name("OpenBench.swift")


async def trial(binary, status, delay, loss, failures):
    paths = []
    dropped = 0
    errors = []
    data = {
        "/api/debug": dict(mac=status["companion"]["mac"], hello=1,
                           hardware="ulanzi-tc001-esp32-4mb", device_name="Desk",
                           firmware_version=status["firmware_version"]),
        "/api/config": dict(brightness=77, wifi_ssid="Desk", configuration_saved=True),
        "/api/status": status,
    }

    async def handle(reader, writer):
        nonlocal dropped
        try:
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            method, path, _ = request.split(b"\r\n")[0].decode().split()
            assert method == "GET" and path in data
            paths.append(path)
            await asyncio.sleep(delay / 1000)
            if dropped < failures and path == "/api/" + loss and (loss == "debug" or "/api/config" in paths):
                dropped += 1
                return  # Close before sending headers.
            body = json.dumps(data[path]).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Cache-Control: no-store\r\nConnection: close\r\n"
                         b"Content-Length: %d\r\n\r\n" % len(body) + body)
            await writer.drain()
        except Exception as error:
            errors.append(error)
        finally:
            writer.close()

    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        flags = ["--hello"] if hello else []
        proc = await asyncio.create_subprocess_exec(binary, str(port), *flags, stdout=asyncio.subprocess.PIPE)
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), 30)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    assert not errors and proc.returncode == 0 and dropped == failures, (errors, paths)
    return float(output), len(paths)


async def main(revisions):
    for revision in revisions:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            if Path(revision).is_dir():
                root = Path(revision)
            else:
                root = folder
                archive = subprocess.check_output(["git", "archive", revision,
                                                   "ios/SugarClock/Core", "protocol/fixtures/companion-status.json"])
                subprocess.run(["tar", "-xf", "-", "-C", folder], input=archive, check=True)
            status = json.loads((root / "protocol/fixtures/companion-status.json").read_text())
            binary = folder / "measure"
            sources = sorted((root / "ios/SugarClock/Core").glob("*.swift"))
            subprocess.run(["swiftc", "-whole-module-optimization", *sources, DRIVER, "-o", binary], check=True)
            for delay in (10, 30, 100, 300):
                for loss in (("healthy", "debug") if hello else ("healthy", "config", "status")):
                    for failures in ([0] if loss == "healthy" else ([1, 2, 3, 4] if delay == 30 else [3])):
                        runs = (trial(binary, status, delay, loss, failures) for _ in range(3))
                        times, counts = zip(*await asyncio.gather(*runs))
                        print(revision, delay, loss, failures, "ms", round(statistics.median(times), 1),
                              "GETs", sorted(set(counts)), flush=True)


if __name__ == "__main__":
    hello = sys.argv[1:2] == ["--hello"]
    if hello:
        del sys.argv[1]
    if len(sys.argv) < 2:
        sys.exit("Supply one or more revisions or fixture directories")
    asyncio.run(main(sys.argv[1:]))
