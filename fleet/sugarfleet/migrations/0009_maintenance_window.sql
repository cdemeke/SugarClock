-- No automatic changes until an administrator selects a fleet default.
CREATE TABLE maintenance_default (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    administrator TEXT NOT NULL,
    changed_at INTEGER NOT NULL
);
-- Keep provenance even after the command history is pruned.
CREATE TABLE managed_windows (
    device_id INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    command_id TEXT REFERENCES commands(id) ON DELETE SET NULL,
    previous_start TEXT NOT NULL,
    previous_end TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL
);
