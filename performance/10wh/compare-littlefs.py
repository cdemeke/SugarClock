"""Measure esptool 4.11.0 write_flash -z requests for two fresh LittleFS images.

Use the Python environment from hil/requirements.txt. Pass the original and
candidate buildfs outputs as arguments. No port is opened. Timings are 8N1
transmission only, excluding replies, connection, erase and device processing.
"""
import argparse
import contextlib
import hashlib
import io
from pathlib import Path
import struct
from unittest.mock import Mock
import zlib

import esptool


class OfflineStub(esptool.ESP32ROM.STUB_CLASS):
    def __init__(self):
        # Bypass serial initialization. Keep esptool's real compression,
        # block splitting, command headers, checksums and SLIP framing.
        self._port = Mock(timeout=3, baudrate=115200)
        self._trace_enabled = False
        self.secure_download_mode = False
        self.blocks = []

    def flash_id(self):
        return 0x164000  # 4 MiB

    def get_secure_boot_enabled(self):
        return False

    def get_encrypted_download_disabled(self):
        return False

    def read(self):
        frame = self._port.write.call_args.args[0]
        packet = frame[1:-1].replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")
        _, op, size, _ = struct.unpack("<BBHI", packet[:8])
        assert size == len(packet) - 8
        reply = b""
        if op == self.ESP_FLASH_DEFL_BEGIN:
            length, self.count, block, offset = struct.unpack("<IIII", packet[8:])
            assert (length, block, offset) == (0x70000, 16384, 0x390000)
        elif op == self.ESP_FLASH_DEFL_DATA:
            assert struct.unpack("<IIII", packet[8:24]) == (size - 16, len(self.blocks), 0, 0)
            self.blocks.append(packet[24:])
        elif op == self.ESP_SPI_FLASH_MD5:
            assert len(self.blocks) == self.count
            self.output = zlib.decompress(b"".join(self.blocks))
            reply = hashlib.md5(self.output).digest()
        else:
            assert op == self.ESP_FLASH_DEFL_END
        return struct.pack("<BBHI", 1, op, len(reply) + 2, 0) + reply + b"\0\0"


def measure(image):
    stub = OfflineStub()
    with image.open("rb") as source, contextlib.redirect_stdout(io.StringIO()):
        args = argparse.Namespace(
            addr_filename=[(0x390000, source)], compress=True, no_stub=False,
            force=False, encrypt=False, encrypt_files=None, erase_all=False,
            flash_mode="dio", flash_freq="40m", flash_size="4MB",
        )
        esptool.write_flash(stub, args)
    assert stub.output == image.read_bytes()
    tx = sum(len(call.args[0]) for call in stub._port.write.call_args_list)
    print(f"{image.name}: {len(stub.blocks)} blocks, {sum(map(len, stub.blocks))} compressed bytes, "
          f"{tx} framed bytes, {tx * 10 / stub._port.baudrate:.3f} s at 115200 baud")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print("esptool", esptool.__version__)
    measure(args.before)
    measure(args.after)
