ALTER TABLE rollout_targets ADD COLUMN auto_retry_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rollout_targets ADD COLUMN last_auto_retry_reason TEXT;
ALTER TABLE rollouts ADD COLUMN pause_reason TEXT;
ALTER TABLE rollouts ADD COLUMN auto_paused_at INTEGER;
