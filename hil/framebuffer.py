"""Capture logical RGB pixels before the TC001's physical brightness correction."""

import re
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from . import BenchError

WIDTH, HEIGHT = 32, 8


@dataclass(frozen=True)
class Frame:
    rgb: bytes
    etag: str

    def __post_init__(self):
        if len(self.rgb) != WIDTH * HEIGHT * 3:
            raise BenchError("Expected 768 bytes of row-major RGB")
        if not re.fullmatch(r'"frame-[0-9a-fA-F]{8}-[0-9]+"', self.etag):
            raise BenchError("Missing or invalid framebuffer ETag")

    @property
    def epoch(self):
        return self.etag.split("-")[1]

    def render(self, path: Path):
        # The firmware already reverses the serpentine rows for HTTP consumers.
        pixels = Image.frombytes("RGB", (WIDTH, HEIGHT), self.rgb)
        pitch = 24
        preview = Image.new("RGB", (WIDTH * pitch, HEIGHT * pitch), "#080a0e")
        draw = ImageDraw.Draw(preview)
        for y in range(HEIGHT):
            for x in range(WIDTH):
                color = pixels.getpixel((x, y))
                left, top = x * pitch, y * pitch
                draw.rounded_rectangle(
                    (left + 2, top + 2, left + 21, top + 21),
                    radius=5,
                    fill=color if any(color) else "#161b21",
                )
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        preview.save(path, format="PNG")


class Framebuffer:
    def __init__(self, clock, device):
        self.clock = clock
        self.device = device
        self.cached = None

    def capture(self) -> Frame:
        for _ in range(16):
            tag = self.cached.etag if self.cached else None
            code, headers, body = self.clock.request("display/frame", etag=tag)
            if headers.get("X-Device-Id") != self.device.efuse_id:
                raise BenchError("Framebuffer eFuse identity mismatch")
            if code == 204:
                # Demand expires after 5 seconds. Wait for the render task.
                self.cached = None
                time.sleep(0.25)
                continue
            if code == 304 and self.cached and headers.get("ETag") == tag:
                return self.cached
            if code != 200:
                raise BenchError(f"Unexpected framebuffer HTTP {code}")
            self.cached = Frame(body, headers.get("ETag", ""))
            return self.cached
        raise BenchError("Display did not publish a fresh frame")
