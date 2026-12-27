-- Timestamps are Unix seconds (UTC). Public numbers are independent of actor IDs.
CREATE TABLE users (
 id INTEGER PRIMARY KEY,
 telegram_id INTEGER NOT NULL UNIQUE,
 username TEXT NOT NULL DEFAULT '',
 first_name TEXT NOT NULL,
 photo TEXT NOT NULL DEFAULT '',
 created INTEGER NOT NULL, last_seen INTEGER NOT NULL, verified INTEGER,
 profile TEXT CHECK(profile IS NULL OR json_valid(profile)),
 profile_version INTEGER NOT NULL DEFAULT 0,
 source TEXT CHECK(source IN ('sheet','manual')),
 sheet_key TEXT UNIQUE, sheet_snapshot TEXT,
 step TEXT NOT NULL DEFAULT 'intro', start_page TEXT NOT NULL DEFAULT 'home',
 archived INTEGER, version INTEGER NOT NULL DEFAULT 1,
 CHECK((verified IS NULL) = (profile IS NULL)),
 CHECK((source IS 'sheet') = (sheet_key IS NOT NULL))
);
CREATE TABLE grants (
 user_id INTEGER PRIMARY KEY REFERENCES users, staff TEXT NOT NULL DEFAULT 'none' CHECK(staff IN ('none','admin','senior')),
 head INTEGER NOT NULL DEFAULT 0, media_tech INTEGER NOT NULL DEFAULT 0,
 actor INTEGER REFERENCES users, since INTEGER NOT NULL, reason TEXT NOT NULL,
 CHECK(media_tech=0 OR staff!='none')
);
CREATE TABLE sessions (
 hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users, csrf_hash TEXT NOT NULL,
 expires INTEGER NOT NULL, transport TEXT NOT NULL
);
CREATE INDEX session_time ON sessions(expires);
CREATE TABLE settings (
 id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE documents (
 id TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL, body TEXT NOT NULL,
 required INTEGER NOT NULL, author INTEGER REFERENCES users, created INTEGER NOT NULL,
 PRIMARY KEY(id, version)
);
CREATE TABLE consents (
 user_id INTEGER NOT NULL REFERENCES users, document TEXT NOT NULL, version INTEGER NOT NULL, accepted INTEGER NOT NULL,
 PRIMARY KEY(user_id,document,version), FOREIGN KEY(document,version) REFERENCES documents(id,version)
);
CREATE TABLE applications (
 id INTEGER PRIMARY KEY, number INTEGER NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES users,
 kind TEXT NOT NULL CHECK(kind IN ('registration','change')), scenario TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','correction','approved','rejected')),
 version INTEGER NOT NULL, submitted INTEGER NOT NULL, due INTEGER NOT NULL, last_reminder INTEGER,
 base_version INTEGER NOT NULL, baseline TEXT, username TEXT NOT NULL
);
CREATE UNIQUE INDEX one_registration ON applications(user_id) WHERE kind='registration';
CREATE UNIQUE INDEX one_open ON applications(user_id) WHERE status IN ('pending','correction');
CREATE INDEX queue ON applications(status,submitted);
CREATE TABLE application_versions (
 application_id INTEGER NOT NULL REFERENCES applications, version INTEGER NOT NULL,
 data TEXT NOT NULL, explanation TEXT NOT NULL, submitted INTEGER NOT NULL, due INTEGER NOT NULL,
 baseline TEXT, PRIMARY KEY(application_id,version)
);
CREATE TABLE reviews (
 application_id INTEGER NOT NULL, version INTEGER NOT NULL, actor INTEGER NOT NULL REFERENCES users,
 at INTEGER NOT NULL, action TEXT NOT NULL, fields TEXT NOT NULL, reason TEXT NOT NULL, level TEXT,
 PRIMARY KEY(application_id,version), FOREIGN KEY(application_id,version) REFERENCES application_versions(application_id,version)
);
CREATE TABLE registration_drafts (
 user_id INTEGER NOT NULL REFERENCES users, scenario TEXT NOT NULL, base_version INTEGER NOT NULL,
 data TEXT NOT NULL, version INTEGER NOT NULL, updated INTEGER NOT NULL,
 PRIMARY KEY(user_id,scenario,base_version)
);
CREATE TABLE restrictions (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users, scope TEXT NOT NULL, reason TEXT NOT NULL,
 actor INTEGER NOT NULL REFERENCES users, created INTEGER NOT NULL, until_at INTEGER, ended INTEGER,
 ended_by INTEGER REFERENCES users
);
CREATE INDEX restriction_active ON restrictions(user_id,ended,until_at);
CREATE TABLE operation_results (
 user_id INTEGER NOT NULL REFERENCES users, key TEXT NOT NULL, fingerprint TEXT NOT NULL, gate TEXT NOT NULL,
 result TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(user_id,key)
);
CREATE TABLE audit (
 id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor INTEGER REFERENCES users,
 subject INTEGER REFERENCES users, event TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX audit_subject ON audit(subject,id);
CREATE TABLE outbox (
 id INTEGER PRIMARY KEY, event_key TEXT NOT NULL, recipient INTEGER NOT NULL REFERENCES users,
 staff_only INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL, route TEXT NOT NULL, created INTEGER NOT NULL,
 delivered INTEGER, discarded INTEGER, UNIQUE(event_key,recipient)
);
CREATE TABLE revision (id INTEGER PRIMARY KEY CHECK(id=1), value INTEGER NOT NULL);
INSERT INTO revision VALUES (1,1);
CREATE TABLE mock_sheet (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL);
CREATE TABLE sync_state (
 id INTEGER PRIMARY KEY CHECK(id=1), last_success INTEGER, next_check INTEGER NOT NULL,
 snapshot TEXT, error TEXT, next_summary INTEGER NOT NULL, summary_from INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sync_runs (
 id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor INTEGER REFERENCES users, scope INTEGER REFERENCES users,
 result TEXT NOT NULL
);
CREATE TABLE discrepancies (
 user_id INTEGER PRIMARY KEY REFERENCES users, reason TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE TABLE maintenance (id INTEGER PRIMARY KEY CHECK(id=1), message TEXT NOT NULL, until_at INTEGER);
