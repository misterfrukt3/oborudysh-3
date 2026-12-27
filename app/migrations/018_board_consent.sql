-- Согласие на показ активистам не распространяется на всех зарегистрированных.
-- Сотрудник остаётся на месте, его визиты и интервалы занятости не меняются.
UPDATE desk_presence SET visible=0, version=version+1 WHERE visible=1;

-- Смена уровня больше не прекращает разовую подписку.
DROP TRIGGER desk_level_lost;
CREATE TRIGGER desk_membership_lost AFTER UPDATE OF archived,verified ON users
WHEN NEW.archived IS NOT NULL OR NEW.verified IS NULL BEGIN
 DELETE FROM desk_watch WHERE user_id=NEW.id;
END;

-- После отзыва доступа старая форма не должна снова стать актуальной.
-- Сохраняется только номер следующей версии, без имени и данных о присутствии.
CREATE TABLE desk_form_versions (
 user_id INTEGER PRIMARY KEY REFERENCES users,
 version INTEGER NOT NULL CHECK(version>0)
);
CREATE TRIGGER desk_presence_removed AFTER DELETE ON desk_presence BEGIN
 INSERT INTO desk_form_versions VALUES(OLD.user_id,OLD.version+1)
 ON CONFLICT(user_id) DO UPDATE SET version=max(version,excluded.version);
END;

-- При первой отметке строки присутствия ещё нет. Снять права могут уже
-- после открытия формы. Для существующей строки действует desk_staff_lost.
CREATE TRIGGER desk_unmarked_staff_lost BEFORE UPDATE OF staff ON grants
WHEN OLD.staff!='none' AND NEW.staff='none'
 AND NOT EXISTS(SELECT 1 FROM desk_presence WHERE user_id=NEW.user_id) BEGIN
 INSERT INTO desk_form_versions VALUES(NEW.user_id,1)
 ON CONFLICT(user_id) DO UPDATE SET version=version+1;
END;

-- При блокировке аккаунта рабочая роль остаётся в grants.
CREATE TRIGGER desk_account_blocked AFTER INSERT ON restrictions
WHEN NEW.scope='account' AND NEW.ended IS NULL
 AND EXISTS(SELECT 1 FROM grants WHERE user_id=NEW.user_id AND staff!='none') BEGIN
 INSERT INTO desk_form_versions SELECT NEW.user_id,1
 WHERE NOT EXISTS(SELECT 1 FROM desk_presence WHERE user_id=NEW.user_id)
 ON CONFLICT(user_id) DO UPDATE SET version=version+1;
 DELETE FROM desk_presence WHERE user_id=NEW.user_id;
END;
