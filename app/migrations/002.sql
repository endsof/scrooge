CREATE TABLE rules(
 id INTEGER PRIMARY KEY, merchant_key TEXT NOT NULL, merchant TEXT NOT NULL, category TEXT NOT NULL,
 kind TEXT NOT NULL, author TEXT DEFAULT 'Владелец', created TEXT DEFAULT CURRENT_TIMESTAMP, cancelled TEXT
);
CREATE UNIQUE INDEX active_rule ON rules(merchant_key) WHERE cancelled IS NULL;
PRAGMA user_version=2;
