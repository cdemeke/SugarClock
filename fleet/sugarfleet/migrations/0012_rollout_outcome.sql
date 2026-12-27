-- Lead with status so summaries can seek to each distinct value. Rollout-only
-- detail reads can still use the existing (rollout_id, installation_id) key.
CREATE INDEX rollout_targets_outcome ON rollout_targets(status, rollout_id, offered_at);
