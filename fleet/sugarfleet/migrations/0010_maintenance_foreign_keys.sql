-- SQLite checks child references for every audit event or registration deleted.
-- Keep these names stable so existing installations can reuse the same indexes.
CREATE INDEX IF NOT EXISTS commands_audit_event ON commands(audit_event_id);
CREATE INDEX IF NOT EXISTS audit_events_target_device ON audit_events(target_device_id);
