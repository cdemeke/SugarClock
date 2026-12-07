CREATE INDEX IF NOT EXISTS rollouts_kind_id ON rollouts(kind, id DESC);
CREATE INDEX IF NOT EXISTS devices_last_seen ON devices(last_seen DESC);
CREATE INDEX IF NOT EXISTS devices_installation_id_lower ON devices(lower(installation_id));
CREATE INDEX IF NOT EXISTS commands_created_at ON commands(created_at);
CREATE INDEX IF NOT EXISTS audit_events_created_at ON audit_events(created_at);
