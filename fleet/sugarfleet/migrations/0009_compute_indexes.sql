-- The implicit rowid (id) gives newest-first order within the stable kind.
CREATE INDEX IF NOT EXISTS rollouts_stable ON rollouts(kind) WHERE kind='stable';
CREATE INDEX IF NOT EXISTS devices_last_seen ON devices(last_seen DESC);

-- Hourly history pruning runs inside the check-in write transaction.
CREATE INDEX IF NOT EXISTS commands_terminal_created ON commands(created_at)
    WHERE status IN ('succeeded','failed','expired');
CREATE INDEX IF NOT EXISTS audit_events_created ON audit_events(created_at);
CREATE INDEX IF NOT EXISTS commands_audit_event ON commands(audit_event_id);

-- Avoid scanning all audit events for each stale registration removed.
CREATE INDEX IF NOT EXISTS audit_events_target_device ON audit_events(target_device_id);
