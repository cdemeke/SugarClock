-- All non-null TEXT statuses, including the empty string, satisfy this bound.
-- Only summaries request it. Without the predicate an ANALYZE-driven skip-scan
-- can use offer time to reorder tied targets in detail and confirmation reads.
CREATE INDEX rollout_targets_outcome ON rollout_targets(status, rollout_id, offered_at)
WHERE status >= '';
