-- Москва в интерфейсе, секунды UTC для каждого действия и обеих границ времени.
CREATE TABLE bookings (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users,
 kind TEXT NOT NULL CHECK(kind IN ('equipment','626','628')), starts INTEGER NOT NULL,
 ends INTEGER NOT NULL CHECK(ends>starts), title TEXT NOT NULL, org TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 purpose TEXT NOT NULL DEFAULT '', responsible INTEGER NOT NULL DEFAULT 0, items TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(items)),
 linked INTEGER REFERENCES bookings, data TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(data)),
 status TEXT NOT NULL DEFAULT 'pending', version INTEGER NOT NULL DEFAULT 1,
 created INTEGER NOT NULL, updated INTEGER NOT NULL, curator INTEGER REFERENCES users,
 opener INTEGER REFERENCES users, receiver INTEGER REFERENCES users,
 approved_by INTEGER REFERENCES users, approved_at INTEGER, due INTEGER, issue_at INTEGER, submitted_at INTEGER, closed_at INTEGER
);
CREATE INDEX booking_author ON bookings(user_id,id DESC);
CREATE INDEX booking_time ON bookings(kind, starts, ends) WHERE closed_at IS NULL;
CREATE INDEX booking_work ON bookings(status,starts);
CREATE TABLE booking_events (
 id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES bookings, version INTEGER NOT NULL,
 actor INTEGER REFERENCES users, at INTEGER NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL, UNIQUE(booking_id,version)
);
CREATE TABLE holdings (
 id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES bookings, unit_id INTEGER NOT NULL REFERENCES units,
 issued INTEGER NOT NULL, issuer INTEGER NOT NULL REFERENCES users, received INTEGER, receiver INTEGER REFERENCES users,
 data TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX one_holder ON holdings(unit_id) WHERE received IS NULL;
CREATE INDEX holdings_booking ON holdings(booking_id,received);
CREATE TABLE channel_sim (
 event_key TEXT PRIMARY KEY, target TEXT NOT NULL, created INTEGER NOT NULL, body TEXT NOT NULL, sent INTEGER,
 attempts INTEGER NOT NULL DEFAULT 0, retry INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE rental_config (id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL, data TEXT NOT NULL);
CREATE TABLE rental_drafts (user_id INTEGER PRIMARY KEY REFERENCES users, version INTEGER NOT NULL, data TEXT, updated INTEGER NOT NULL);
CREATE TABLE kits (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', items TEXT NOT NULL, published INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1, removed INTEGER);
CREATE TABLE studio_blocks (id INTEGER PRIMARY KEY, room TEXT NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL, reason TEXT NOT NULL, actor INTEGER NOT NULL REFERENCES users, removed INTEGER);
CREATE TABLE transfers (id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES bookings, slot TEXT NOT NULL, sender INTEGER NOT NULL REFERENCES users, recipient INTEGER NOT NULL REFERENCES users, created INTEGER NOT NULL, ended INTEGER);
CREATE UNIQUE INDEX one_transfer ON transfers(booking_id,slot) WHERE ended IS NULL;
CREATE TABLE schedule_offers (booking_id INTEGER PRIMARY KEY REFERENCES bookings, actor INTEGER NOT NULL REFERENCES users, options TEXT NOT NULL, reason TEXT NOT NULL, at INTEGER NOT NULL);
CREATE TABLE dispute_resolutions (user_id INTEGER PRIMARY KEY REFERENCES users, selection TEXT, signature TEXT NOT NULL, actor INTEGER REFERENCES users, at INTEGER NOT NULL);
