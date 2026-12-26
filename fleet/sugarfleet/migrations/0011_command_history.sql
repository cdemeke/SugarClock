-- Keep delivery and acknowledgement updates out of this index.
CREATE INDEX commands_device_history ON commands(device_id, created_at DESC);
