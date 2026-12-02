CREATE TABLE admin_api_tokens (
 id TEXT PRIMARY KEY,
 label TEXT NOT NULL,
 owner TEXT NOT NULL,
 token_hash TEXT NOT NULL,
 scopes_json TEXT NOT NULL,
 candidate_devices_json TEXT NOT NULL DEFAULT '[]',
 created_at INTEGER NOT NULL,
 expires_at INTEGER,
 last_used_at INTEGER,
 revoked_at INTEGER
);
CREATE INDEX admin_api_tokens_owner ON admin_api_tokens(owner, revoked_at);
ALTER TABLE rollouts ADD COLUMN stage_changed_at INTEGER;
