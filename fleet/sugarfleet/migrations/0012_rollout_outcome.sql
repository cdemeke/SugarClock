-- Unary + keeps every status value but makes the key an expression. A plain
-- status key can change STAT4's plan for filtered details even when unused.
-- The bound includes every non-null TEXT status, including the empty string.
-- Only summaries request it, so detail reads cannot skip-scan this index
-- by rollout_id and reorder tied targets by offer time.
CREATE INDEX rollout_targets_outcome ON rollout_targets(+status, rollout_id, offered_at)
WHERE +status >= '';
