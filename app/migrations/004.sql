ALTER TABLE extractions ADD COLUMN model TEXT NOT NULL DEFAULT 'codex';
ALTER TABLE extractions ADD COLUMN usage TEXT NOT NULL DEFAULT '{}';
PRAGMA user_version=4;
