-- 07, 12.06 и 19.06. Назначения остаются в bookings, а исполнители в work_events.
CREATE TABLE desk_presence (
 user_id INTEGER PRIMARY KEY REFERENCES users,
 version INTEGER NOT NULL,
 started INTEGER NOT NULL, until_at INTEGER NOT NULL, ended INTEGER,
 visible INTEGER NOT NULL CHECK(visible IN (0,1)),
 willing INTEGER NOT NULL CHECK(willing IN (0,1)),
 busy TEXT NOT NULL CHECK(json_valid(busy)), busy_now INTEGER NOT NULL,
 CHECK(started < until_at)
);
CREATE TABLE desk_watch (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER UNIQUE NOT NULL REFERENCES users, created INTEGER NOT NULL
);
-- Согласие на показ не возобновляется после повторного назначения.
CREATE TRIGGER desk_staff_lost AFTER UPDATE OF staff ON grants
WHEN OLD.staff!='none' AND NEW.staff='none' BEGIN
 DELETE FROM desk_presence WHERE user_id=NEW.user_id;
END;
CREATE TRIGGER desk_level_lost AFTER UPDATE OF profile,archived,verified ON users
WHEN NEW.archived IS NOT NULL OR NEW.verified IS NULL OR json_extract(NEW.profile,'$.level') IS NOT 'Активист' BEGIN
 DELETE FROM desk_watch WHERE user_id=NEW.id;
END;
-- Локальная доставка и имитация внешнего канала завершают подписку только по факту доставки.
CREATE TRIGGER desk_delivered AFTER UPDATE OF delivered ON outbox
WHEN NEW.delivered IS NOT NULL AND NEW.event_key LIKE 'desk-board:%' BEGIN
 DELETE FROM desk_watch WHERE user_id=NEW.recipient AND ('desk-board:' || id)=NEW.event_key;
END;
CREATE TRIGGER desk_cancel AFTER DELETE ON desk_watch BEGIN
 UPDATE outbox SET discarded=COALESCE(discarded, OLD.created)
 WHERE recipient=OLD.user_id AND event_key=('desk-board:' || OLD.id) AND delivered IS NULL;
END;
CREATE TABLE task_search (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users,
 query TEXT NOT NULL, needle TEXT NOT NULL, UNIQUE(user_id,needle)
);
CREATE TABLE task_presets (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users,
 label TEXT NOT NULL, filters TEXT NOT NULL CHECK(json_valid(filters)), UNIQUE(user_id,label)
);
CREATE INDEX tasks_archive ON bookings(closed_at, id);
CREATE INDEX task_history ON work_events(at,event,actor);
CREATE INDEX task_order_history ON booking_events(at,booking_id);

-- Только фактическая смена сотрудника. Приглашение до принятия ничего не передаёт.
CREATE TABLE task_transferred (
 id INTEGER PRIMARY KEY,
 booking_id INTEGER NOT NULL REFERENCES bookings,
 slot TEXT NOT NULL CHECK(slot IN ('opener','receiver')),
 previous INTEGER NOT NULL REFERENCES users, successor INTEGER NOT NULL REFERENCES users,
 scheduled INTEGER NOT NULL, changed INTEGER NOT NULL
);
CREATE INDEX tasks_former ON task_transferred(previous,changed);
CREATE TRIGGER tasks_ownership AFTER UPDATE OF opener,receiver,curator ON bookings
WHEN OLD.closed_at IS NULL BEGIN
 INSERT INTO task_transferred(booking_id,slot,previous,successor,scheduled,changed)
 SELECT NEW.id,'opener',coalesce(OLD.opener,CASE WHEN OLD.kind='equipment' THEN OLD.curator END),coalesce(NEW.opener,CASE WHEN NEW.kind='equipment' THEN NEW.curator END),OLD.starts,NEW.updated
 WHERE OLD.issue_at IS NULL AND coalesce(OLD.opener,CASE WHEN OLD.kind='equipment' THEN OLD.curator END) != coalesce(NEW.opener,CASE WHEN NEW.kind='equipment' THEN NEW.curator END);
 INSERT INTO task_transferred(booking_id,slot,previous,successor,scheduled,changed)
 SELECT NEW.id,'receiver',coalesce(OLD.receiver,CASE WHEN OLD.kind='equipment' THEN OLD.curator END),coalesce(NEW.receiver,CASE WHEN NEW.kind='equipment' THEN NEW.curator END),OLD.ends,NEW.updated
 WHERE coalesce(OLD.receiver,CASE WHEN OLD.kind='equipment' THEN OLD.curator END) != coalesce(NEW.receiver,CASE WHEN NEW.kind='equipment' THEN NEW.curator END);
END;
