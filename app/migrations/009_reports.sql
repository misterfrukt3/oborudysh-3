-- Изолированные доставки и обмен. Ни одна запись не попадает в очередь реального бота.
CREATE TABLE report_settings (
 scope TEXT PRIMARY KEY, version INTEGER NOT NULL, updated INTEGER NOT NULL, body TEXT NOT NULL CHECK(json_valid(body))
);
CREATE TABLE report_demand (
 id INTEGER PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users, booking INTEGER REFERENCES bookings,
 model INTEGER NOT NULL REFERENCES models, starts INTEGER NOT NULL, ends INTEGER NOT NULL,
 wanted INTEGER NOT NULL, missing INTEGER NOT NULL, at INTEGER NOT NULL
);
CREATE INDEX report_demand_user ON report_demand(uid,booking,model,id);
CREATE TABLE report_cards (
 booking INTEGER PRIMARY KEY REFERENCES bookings, version INTEGER NOT NULL,
 generation INTEGER NOT NULL DEFAULT 1, body TEXT NOT NULL, updated INTEGER NOT NULL
);
CREATE TABLE report_runs (
 key TEXT PRIMARY KEY, mode TEXT NOT NULL, uid INTEGER REFERENCES users, day TEXT NOT NULL,
 plan TEXT, due INTEGER NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'waiting',
 created INTEGER NOT NULL
);
CREATE INDEX report_runs_due ON report_runs(state,expires);
CREATE TABLE report_parts (
 id INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES report_runs, part INTEGER NOT NULL,
 state TEXT NOT NULL DEFAULT 'waiting', keys_json TEXT NOT NULL CHECK(json_valid(keys_json)),
 attempts INTEGER NOT NULL DEFAULT 0, retry INTEGER NOT NULL DEFAULT 0, sent INTEGER,
 error TEXT, body TEXT CHECK(body IS NULL OR json_valid(body)), audience TEXT NOT NULL,
 UNIQUE(run,part)
);
CREATE INDEX report_outstanding ON report_parts(state,retry);
CREATE TABLE report_seen (event TEXT PRIMARY KEY, part INTEGER NOT NULL REFERENCES report_parts);
CREATE TABLE report_faults (
 mode TEXT NOT NULL, part INTEGER NOT NULL, error TEXT NOT NULL CHECK(error IN ('down','lost')),
 times INTEGER NOT NULL, PRIMARY KEY(mode,part)
);
CREATE TABLE report_health(id INTEGER PRIMARY KEY CHECK(id=1), tick INTEGER, sync INTEGER);
INSERT INTO report_health VALUES(1,NULL,NULL);
CREATE TABLE report_daily (
 day TEXT PRIMARY KEY, at INTEGER NOT NULL, winners TEXT NOT NULL CHECK(json_valid(winners))
);
CREATE TABLE report_scores (
 id TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users, label TEXT NOT NULL, at INTEGER NOT NULL,
 booking INTEGER REFERENCES bookings, day TEXT REFERENCES report_daily, kind TEXT NOT NULL,
 amount INTEGER NOT NULL, rate INTEGER NOT NULL, reason TEXT NOT NULL,
 original TEXT REFERENCES report_scores, actor INTEGER REFERENCES users
);
CREATE INDEX report_scores_time ON report_scores(at,uid);
CREATE TABLE report_exports (
 key TEXT PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL, sheet TEXT NOT NULL,
 at INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'waiting', sent INTEGER, error TEXT,
 retry INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX report_exports_due ON report_exports(state,retry);
CREATE TABLE report_sheet (
 key TEXT PRIMARY KEY, sheet TEXT NOT NULL, content TEXT NOT NULL CHECK(json_valid(content)), written INTEGER NOT NULL
);
CREATE TRIGGER report_score_added AFTER INSERT ON report_scores BEGIN
 INSERT INTO report_exports(key,kind,ref,sheet,at) VALUES('points:'||NEW.id,'points',NEW.id,'Баллы',NEW.at);
END;
CREATE TRIGGER report_final AFTER UPDATE ON bookings
WHEN NEW.closed_at IS NOT NULL AND
 (OLD.closed_at IS NULL OR OLD.status!=NEW.status OR OLD.kind!=NEW.kind OR
 json_extract(NEW.data,'$.reason') IS NOT json_extract(OLD.data,'$.reason') OR
 OLD.starts!=NEW.starts OR OLD.ends!=NEW.ends OR OLD.closed_at!=NEW.closed_at) BEGIN
 INSERT INTO report_exports(key,kind,ref,sheet,at) VALUES('v3:'||NEW.kind||':'||NEW.id,'final',NEW.id,
 CASE NEW.kind WHEN 'equipment' THEN 'Заявки' ELSE NEW.kind END,NEW.updated)
 ON CONFLICT(key) DO UPDATE SET state='waiting',at=excluded.at,sent=NULL,retry=0,error=NULL;
END;
CREATE TRIGGER report_final_insert AFTER INSERT ON bookings WHEN NEW.closed_at IS NOT NULL BEGIN
 INSERT INTO report_exports(key,kind,ref,sheet,at) VALUES('v3:'||NEW.kind||':'||NEW.id,'final',NEW.id,
 CASE NEW.kind WHEN 'equipment' THEN 'Заявки' ELSE NEW.kind END,NEW.updated);
END;
INSERT INTO report_exports(key,kind,ref,sheet,at)
 SELECT 'v3:'||kind||':'||id,'final',id,CASE kind WHEN 'equipment' THEN 'Заявки' ELSE kind END,updated
 FROM bookings WHERE closed_at IS NOT NULL;
CREATE TABLE report_snapshots (
 key TEXT PRIMARY KEY, updated INTEGER NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL CHECK(json_valid(body))
);
CREATE INDEX report_created ON bookings(created);
CREATE INDEX report_actions ON booking_events(at,booking_id);
CREATE INDEX report_work ON work_events(at,event);
