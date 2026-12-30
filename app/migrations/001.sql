CREATE TABLE batches(
 id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
 fingerprint TEXT NOT NULL, schema_version TEXT NOT NULL, parser TEXT NOT NULL,
 reason TEXT NOT NULL, choices TEXT NOT NULL, rolled_back TEXT
);
CREATE TABLE accounts(id TEXT PRIMARY KEY, bank TEXT, kind TEXT, currency TEXT);
CREATE TABLE statements(
 id INTEGER PRIMARY KEY, batch INTEGER REFERENCES batches, account TEXT REFERENCES accounts,
 fingerprint TEXT NOT NULL, manifest TEXT NOT NULL, report TEXT NOT NULL
);
CREATE TABLE transactions(
 id INTEGER PRIMARY KEY, account TEXT REFERENCES accounts, day TEXT NOT NULL, amount INTEGER NOT NULL
);
CREATE TABLE source_rows(
 id INTEGER PRIMARY KEY, statement INTEGER REFERENCES statements, position INTEGER NOT NULL,
 original TEXT NOT NULL, UNIQUE(statement,position)
);
CREATE TABLE evidence(source INTEGER PRIMARY KEY REFERENCES source_rows, tx INTEGER REFERENCES transactions);
CREATE INDEX tx_sources ON evidence(tx);
CREATE VIEW active AS
 SELECT e.tx, r.id source, r.statement, r.original, s.manifest, s.report, s.batch, b.reason
 FROM evidence e JOIN source_rows r ON e.source=r.id JOIN statements s ON r.statement=s.id
 JOIN batches b ON s.batch=b.id WHERE b.rolled_back IS NULL;
CREATE TABLE decisions(
 id INTEGER PRIMARY KEY, tx INTEGER REFERENCES transactions, previous TEXT, value TEXT,
 author TEXT DEFAULT 'Владелец', reason TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX tx_decisions ON decisions(tx,id);
CREATE TABLE link_groups(
 id INTEGER PRIMARY KEY, kind TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP,
 author TEXT DEFAULT 'Владелец', cancelled TEXT
);
CREATE TABLE link_members(
 link INTEGER REFERENCES link_groups, tx INTEGER REFERENCES transactions, PRIMARY KEY(link,tx)
);
CREATE TABLE events(id INTEGER PRIMARY KEY, name TEXT NOT NULL, start TEXT, end TEXT, aliases TEXT);
CREATE TABLE event_members(
 event INTEGER REFERENCES events, tx INTEGER REFERENCES transactions,
 status TEXT CHECK(status IN ('proposed','included','excluded')), method TEXT, explanation TEXT,
 PRIMARY KEY(event,tx)
);
PRAGMA user_version=1;
