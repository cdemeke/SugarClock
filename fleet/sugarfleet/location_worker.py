"""Bounded background geolocation with deduplication and a provider circuit breaker."""

import queue
import sqlite3
import threading
import time

from .geolocation import lookup_approximate_location


class LocationWorker:
    def __init__(self, database, *, queue_size=128, synchronous=False):
        self.database = database
        self.synchronous = synchronous
        self.jobs = queue.Queue(maxsize=queue_size)
        self.pending = set()
        self.lock = threading.Lock()
        self.consecutive_failures = 0
        self.circuit_until = 0.0
        if not synchronous:
            threading.Thread(
                target=self._run, name="fleet-geolocation", daemon=True
            ).start()

    def submit(self, device_id, source_ip, checked_at):
        with self.lock:
            if device_id in self.pending:
                return False
            if time.monotonic() < self.circuit_until:
                return False
            self.pending.add(device_id)
        job = (device_id, source_ip, checked_at)
        if self.synchronous:
            self._process(job)
            return True
        try:
            self.jobs.put_nowait(job)
            return True
        except queue.Full:
            with self.lock:
                self.pending.discard(device_id)
            return False

    def _run(self):
        while True:
            self._process_batch()

    def _process_batch(self):
        job = self.jobs.get()
        previous = None
        # This is the only consumer. Count the waiting jobs once, leaving them
        # in the bounded queue until their turn. No address survives this call.
        for index in range(1 + self.jobs.qsize()):
            if index:
                job = self.jobs.get_nowait()
            try:
                previous = self._process(job, previous)
            except Exception:
                # A provider or database failure must not kill the only worker.
                previous = None
            finally:
                self.jobs.task_done()

    def _process(self, job, previous=None):
        device_id, source_ip, checked_at = job
        location = None
        try:
            if time.monotonic() >= self.circuit_until:
                if previous and previous[0] == source_ip:
                    location = previous[1]
                else:
                    try:
                        location = lookup_approximate_location(source_ip)
                    except Exception:
                        location = None
            with self.lock:
                if location:
                    self.consecutive_failures = 0
                    self.circuit_until = 0.0
                else:
                    self.consecutive_failures += 1
                    if self.consecutive_failures >= 3:
                        self.circuit_until = time.monotonic() + 10 * 60
            connection = sqlite3.connect(self.database, timeout=5)
            try:
                connection.execute("PRAGMA busy_timeout = 5000")
                if location:
                    connection.execute(
                        "UPDATE devices SET detected_city=?, detected_region=?, detected_country_code=?, "
                        "detected_location_checked_at=? WHERE id=?",
                        (
                            location["city"],
                            location["region"],
                            location["country_code"],
                            checked_at,
                            device_id,
                        ),
                    )
                else:
                    connection.execute(
                        "UPDATE devices SET detected_location_checked_at=? WHERE id=?",
                        (checked_at, device_id),
                    )
                connection.commit()
            finally:
                connection.close()
            return (source_ip, location) if location else None
        finally:
            with self.lock:
                self.pending.discard(device_id)


def init_app(app):
    app.extensions["location_worker"] = LocationWorker(
        app.config["DATABASE"],
        queue_size=app.config["IP_GEOLOCATION_QUEUE_SIZE"],
        synchronous=app.config.get("IP_GEOLOCATION_SYNCHRONOUS", False),
    )
