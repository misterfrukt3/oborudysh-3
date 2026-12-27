-- Снимки находятся только в имитации закрытого канала на тестовой БД.
CREATE TABLE work_events (
  booking_id INTEGER NOT NULL REFERENCES bookings, version INTEGER NOT NULL, event TEXT NOT NULL,
  actor INTEGER NOT NULL REFERENCES users, at INTEGER NOT NULL, detail TEXT NOT NULL CHECK(json_valid(detail)),
  PRIMARY KEY(booking_id,version)
);
CREATE TABLE work_photos (
  id INTEGER PRIMARY KEY AUTOINCREMENT, booking_id INTEGER NOT NULL REFERENCES bookings,
  owner INTEGER NOT NULL REFERENCES users, purpose TEXT NOT NULL CHECK(purpose IN ('submit','receive','exchange','studio','issue','extra','part')),
  added INTEGER NOT NULL, fingerprint TEXT NOT NULL, picture BLOB NOT NULL, attached INTEGER,
  FOREIGN KEY (booking_id,attached) REFERENCES work_events(booking_id,version)
);
CREATE UNIQUE INDEX work_staged ON work_photos(booking_id,owner,purpose,fingerprint) WHERE attached IS NULL;
CREATE INDEX work_media ON work_photos(booking_id,attached);
CREATE INDEX work_age ON work_photos(added);
CREATE TABLE work_reviews (
  booking_id INTEGER NOT NULL, version INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
  actor INTEGER REFERENCES users, decided INTEGER, reason TEXT,
  PRIMARY KEY(booking_id,version), FOREIGN KEY (booking_id,version) REFERENCES work_events
);
CREATE TABLE work_cases (
  id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES bookings, version INTEGER NOT NULL,
  reported INTEGER NOT NULL, reporter INTEGER NOT NULL REFERENCES users, kind TEXT NOT NULL,
  description TEXT NOT NULL, location TEXT, holding_id INTEGER REFERENCES holdings, unit_id INTEGER REFERENCES units,
  presented INTEGER REFERENCES units, related INTEGER REFERENCES work_cases, target INTEGER REFERENCES bookings,
  effect TEXT, feature TEXT, block_id INTEGER REFERENCES studio_blocks,
  status TEXT NOT NULL DEFAULT 'open', resolved INTEGER, revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX work_case_unit ON work_cases(unit_id,resolved);
CREATE INDEX work_case_booking ON work_cases(booking_id,resolved);
CREATE TABLE work_decisions (
  id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES work_cases,
  actor INTEGER NOT NULL REFERENCES users, at INTEGER NOT NULL, verdict TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE INDEX work_decision_case ON work_decisions(case_id,id);
CREATE TABLE work_config (
  id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL,
  maximum INTEGER NOT NULL CHECK(maximum BETWEEN 1 AND 10), places TEXT NOT NULL CHECK(json_valid(places))
);
INSERT INTO work_config VALUES(1,1,5,'[{"place":"Рубка","instruction":"Оставь комплект в согласованном месте. Проверь, что на снимках видны все вещи."}]');
