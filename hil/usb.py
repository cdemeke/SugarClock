"""Match macOS CH340s by topology and connection session, never enumeration order."""

import fcntl
import plistlib
import struct
import subprocess
import termios
from xml.parsers.expat import ExpatError

import serial
from serial.tools.list_ports import comports

from . import BenchError
from .registry import Device

CH340 = (0x1A86, 0x7523)


def sessions(node):
    if (node.get("idVendor"), node.get("idProduct")) == CH340:
        # Match pyserial's macOS location_to_string, including downstream hubs.
        location = node["locationID"]
        session = node.get("sessionID")
        if type(location) is not int or type(session) is not int or session <= 0:
            raise BenchError("Missing or invalid USB location or session from ioreg")
        ports = []
        for bit in range(20, -1, -4):
            number = (location >> bit) & 15
            if not number:
                break
            ports.append(str(number))
        yield f"{location >> 24}-" + ".".join(ports), session
    for child in node.get("IORegistryEntryChildren", []):
        yield from sessions(child)


def adapters():
    try:
        tree = plistlib.loads(
            subprocess.check_output(["ioreg", "-p", "IOUSB", "-a", "-l"], timeout=5)
        )
        connections = {}
        for location, session in sessions(tree):
            if location in connections:
                raise BenchError(f"Ambiguous CH340 location {location} in ioreg")
            connections[location] = session
    except (
        OSError,
        subprocess.SubprocessError,
        plistlib.InvalidFileException,
        ExpatError,
        KeyError,
        TypeError,
        AttributeError,
        ValueError,
    ):
        raise BenchError("Unable to read USB topology from macOS ioreg") from None
    return [(p, connections.get(p.location)) for p in comports() if (p.vid, p.pid) == CH340]


def port_for(device: Device):
    if device.usb_session is None:
        raise BenchError("No confirmed USB pairing")
    matches = [
        p
        for p, session in adapters()
        if p.location == device.usb_location and session == device.usb_session
    ]
    if len(matches) != 1:
        raise BenchError(
            f"USB {device.usb_location} missing or reconnected. Confirm pairing again."
        )
    return matches[0].device


class ClockSerial(serial.Serial):
    def _update_dtr_state(self):
        # pyserial 3.5 normally deasserts DTR before RTS. On a CH340, the
        # intermediate state can pulse EN. Clear both bits in one macOS ioctl.
        if not self.is_open and not self.dtr and not self.rts:
            mask = termios.TIOCM_DTR | termios.TIOCM_RTS
            fcntl.ioctl(self.fd, termios.TIOCMBIC, struct.pack("I", mask))
        else:
            super()._update_dtr_state()


def open_port(device: Device):
    port = ClockSerial(port=None, baudrate=115200, timeout=0.2, exclusive=True)
    port.dtr = False
    port.rts = False
    port.port = port_for(device)
    port.open()
    return port
