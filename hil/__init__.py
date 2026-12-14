"""Local hardware bench for explicitly enrolled SugarClock development devices."""

import os
from pathlib import Path

LOCAL = Path(
    os.environ.get("HIL_HOME", Path(__file__).resolve().parents[1] / ".hil-local")
)
HARDWARE = "ulanzi-tc001-esp32-4mb"


class BenchError(Exception):
    """Safe to print. Never include raw HTTP, serial, or credential data."""
