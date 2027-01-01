ALTER TABLE releases ADD COLUMN github_tag TEXT;
ALTER TABLE releases ADD COLUMN commit_sha TEXT;
ALTER TABLE releases ADD COLUMN summary_text TEXT;

CREATE TABLE release_reports (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 release_id INTEGER NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
 firmware_sha256 TEXT NOT NULL,
 stage TEXT NOT NULL CHECK(stage IN ('build','dev','stable')),
 run_id TEXT NOT NULL,
 sequence INTEGER NOT NULL CHECK(sequence >= 0),
 status TEXT NOT NULL CHECK(status IN ('running','passed','failed')),
 started_at INTEGER NOT NULL,
 deadline_at INTEGER,
 finished_at INTEGER,
 received_at INTEGER NOT NULL,
 actor TEXT NOT NULL,
 report_json TEXT NOT NULL,
 UNIQUE(release_id, stage, run_id, sequence)
);
CREATE INDEX release_reports_lookup ON release_reports(release_id, stage, id DESC);

CREATE TABLE release_approvals (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 release_id INTEGER NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
 firmware_sha256 TEXT NOT NULL,
 actor TEXT NOT NULL,
 approved_at INTEGER NOT NULL,
 notes TEXT NOT NULL DEFAULT '',
 UNIQUE(release_id, firmware_sha256)
);
