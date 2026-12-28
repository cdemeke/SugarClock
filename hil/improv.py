"""SugarClock's Improv Serial v1 dialect (src/improv_serial.cpp).

No port discovery, credential storage or automatic provisioning. The caller
must supply an already authorized stream for a deliberate clean-slate test.
"""

import time

from . import BenchError

HEADER = b"IMPROV\x01"
STATE, ERROR, COMMAND, RESULT = 1, 2, 3, 4
WIFI, READY = 1, 2
MAX_DATA = 256 - 10


def packet(kind, data):
    if kind not in (STATE, ERROR, COMMAND, RESULT) or len(data) > MAX_DATA:
        raise BenchError("Invalid Improv packet")
    frame = HEADER + bytes([kind, len(data)]) + data
    return frame + bytes([sum(frame[6:]) & 255])


def wifi_settings(ssid: str, password: str) -> bytes:
    name, key = ssid.encode(), password.encode()
    if not 1 <= len(name) <= 32 or len(key) > 63 or b"\0" in name + key:
        raise BenchError("Invalid Wi-Fi field length or NUL")
    fields = bytes([len(name)]) + name + bytes([len(key)]) + key
    return packet(COMMAND, bytes([WIFI, len(fields)]) + fields)


class Decoder:
    """Incremental parser for binary frames interleaved with console logs."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        frames = []
        while True:
            start = self.buffer.find(HEADER)
            if start == -1:
                del self.buffer[: -(len(HEADER) - 1)]
                break
            del self.buffer[:start]
            if len(self.buffer) < 9:
                break
            kind, length = self.buffer[7:9]
            if kind not in (STATE, ERROR, COMMAND, RESULT) or length > MAX_DATA:
                del self.buffer[0]
                continue
            end = 9 + length
            if len(self.buffer) <= end:
                break
            if sum(self.buffer[6:end]) & 255 != self.buffer[end]:
                del self.buffer[0]
                continue
            frames.append((kind, bytes(self.buffer[9:end])))
            del self.buffer[: end + 1]
        return frames


def provision(stream, ssid, password, *, timeout=30):
    """Wait for READY, send once and return the URL from the Wi-Fi RPC result."""
    request = wifi_settings(ssid, password)
    decoder = Decoder()
    deadline = time.monotonic() + timeout
    sent = False
    while time.monotonic() < deadline:
        for kind, data in decoder.feed(stream.read(256)):
            if not sent and kind == STATE and data == bytes([READY]):
                if stream.write(request) != len(request):
                    raise BenchError("Short Improv write")
                sent = True
            elif sent and kind == ERROR and data != b"\x00":
                raise BenchError("Clock rejected Improv Wi-Fi trial")
            elif sent and kind == RESULT and data[:1] == bytes([WIFI]):
                if (
                    len(data) < 3
                    or data[1] != 1
                    or data[2] != len(data) - 3
                    or not data[3:].startswith(b"http://")
                    or not data[3:].isascii()
                ):
                    raise BenchError("Invalid Improv Wi-Fi result")
                return data[3:].decode("ascii")
    raise BenchError("Improv trial timed out")
