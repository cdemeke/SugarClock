"""One-client synthetic HTTPS origin. No request logging or upstream connections."""

import json
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from . import BenchError
from .registry import check_ip


def definitions():
    plans = json.loads(Path(__file__).with_name("scenarios.json").read_text())
    for steps in plans.values():
        if not isinstance(steps, list) or not steps or len(steps) > 100:
            raise BenchError("Invalid scenario length")
        for step in steps:
            if not isinstance(step, dict) or set(step) - {
                "status",
                "value",
                "age",
                "delay",
                "freeze",
                "trend",
                "fault",
            }:
                raise BenchError("Invalid synthetic field")
            for key, lo, hi in (
                ("value", 70, 180),
                ("delay", 0, 30),
                ("age", 0, 86400),
            ):
                if key in step and (
                    type(step[key]) is not int or not lo <= step[key] <= hi
                ):
                    raise BenchError("Invalid synthetic parameter")
            if (
                step.get("trend", "Flat") not in ("Flat", "Rising", "Falling")
                or step.get("fault")
                not in (None, "drop", "malformed", "missing", "offline")
                or step.get("status", 200) not in (200, 401, 403, 429, 500, 503)
                or type(step.get("freeze", False)) is not bool
                or (step.get("fault") == "offline" and len(steps) != 1)
            ):
                raise BenchError("Invalid synthetic response")
    return plans


def response(step, now, started):
    code = step.get("status", 200)
    if code != 200:
        return code, b"{}"
    if step.get("fault") == "malformed":
        return code, b'{"glucose":'
    timestamp = int(started if step.get("freeze") else now) - step.get("age", 0)
    payload = {
        "timestamp": timestamp,
        "trend": step.get("trend", "Flat"),
        "force_mode": 1,
    }
    if step.get("fault") != "missing":
        payload["glucose"] = step.get("value", 111)
    return code, json.dumps(payload).encode()


def tls_context(host):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    subject = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "SugarClock local lab")]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=3))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address(host))]), False
        )
        .sign(key, hashes.SHA256())
    )
    with tempfile.TemporaryDirectory() as tmp:
        pem = Path(tmp) / "server.pem"
        pem.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            + cert.public_bytes(serialization.Encoding.PEM)
        )
        context.load_cert_chain(pem)
    return context


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        origin = self.server.origin
        if (
            self.path != origin.path
            or "Authorization" in self.headers
            or "Cookie" in self.headers
        ):
            self.send_error(403)
            return
        with origin.lock:
            step = origin.steps[origin.requests % len(origin.steps)]
            origin.requests += 1
            closing, started = origin.closing, origin.started
        if step.get("fault") == "drop" or closing.wait(step.get("delay", 0)):
            return
        code, data = response(step, time.time(), started)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def bind_interface(sock, host):
    # Darwin netinet/in.h. Privileged ports can require INADDR_ANY even
    # without a privileged service on the selected private interface.
    ip_bound_if = getattr(socket, "IP_BOUND_IF", 25)
    check_ip(host)
    for index, name in socket.if_nameindex():
        result = subprocess.run(
            ["/usr/sbin/ipconfig", "getifaddr", name],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
        if result.returncode == 0 and result.stdout.strip() == host:
            sock.setsockopt(socket.IPPROTO_IP, ip_bound_if, index)
            if index and sock.getsockopt(socket.IPPROTO_IP, ip_bound_if) == index:
                sock.bind(("", 443))
                return
            break
    raise BenchError("Cannot isolate port 443 on the lab interface")


class Listener(HTTPServer):
    def server_bind(self):
        try:
            super().server_bind()
        except PermissionError:
            host, port = self.server_address
            if sys.platform != "darwin" or port != 443 or host == "127.0.0.1":
                raise
            bind_interface(self.socket, host)
            self.server_name, self.server_port = host, port

    def verify_request(self, request, address):
        return (
            address[0] == self.origin.peer
            and request.getsockname()[0] == self.origin.host
        )

    def finish_request(self, request, address):
        request.settimeout(4)
        if self.origin.context is None:
            super().finish_request(request, address)
            return
        with self.origin.context.wrap_socket(request, server_side=True) as client:
            super().finish_request(client, address)

    def handle_error(self, *args):
        # Includes raw TCP probes on 443 and deliberately disconnected clients.
        pass


class Origin:
    def __init__(self, host="127.0.0.1", peer="127.0.0.1", port=0, path="/glucose", *, tls=False):
        if host != "127.0.0.1" or peer != "127.0.0.1":
            check_ip(host)
            check_ip(peer)
        self.host, self.peer, self.port, self.path = host, peer, port, path
        self.context = tls_context(host) if tls else None
        self.plans = definitions()
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self.server = None

    def select(self, name):
        if name not in self.plans:
            raise BenchError("Unknown synthetic scenario")
        offline = self.plans[name][0].get("fault") == "offline"
        if offline:
            self.close()
        with self.lock:
            self.closing.set()
            self.steps = self.plans[name]
            self.started = time.time()
            self.requests = 0
            self.closing = threading.Event()
        if offline or self.server:
            return
        try:
            self.server = Listener((self.host, self.port), Handler)
        except (OSError, subprocess.SubprocessError):
            raise BenchError(
                "Lab HTTPS bind failed. Check the interface, permissions and port availability."
            ) from None
        self.server.origin = self
        self.port = self.server.server_port
        self.worker = threading.Thread(
            target=self.server.serve_forever, args=(0.05,), daemon=True
        )
        self.worker.start()

    def close(self):
        if self.server:
            self.closing.set()
            self.server.shutdown()
            self.server.server_close()
            self.worker.join()
            self.server = None

    @property
    def url(self):
        scheme = "https" if self.context is not None else "http"
        return f"{scheme}://{self.host}:{self.port}{self.path}"


def serve(args):
    if not 1 <= args.port <= 65535:
        raise BenchError("Invalid port")
    origin = Origin(port=args.port)
    origin.select(args.scenario)
    try:
        print(args.scenario, origin.url, flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        origin.close()
