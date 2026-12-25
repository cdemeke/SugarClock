-- Server timestamps are in seconds. Collapse same-second delivery retries.
CREATE TABLE firmware_checkins (
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    observed_at INTEGER NOT NULL,
    version TEXT NOT NULL,
    uptime_seconds INTEGER NOT NULL,
    PRIMARY KEY (device_id, observed_at)
) WITHOUT ROWID;
CREATE INDEX firmware_checkins_time ON firmware_checkins(observed_at);
