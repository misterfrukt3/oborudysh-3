-- Старые профили и записи о смене прав сохраняем. Участие в Media Tech
-- теперь полностью определяется служебной ролью, в том числе при понижении.
CREATE TABLE grants_new (
 user_id INTEGER PRIMARY KEY REFERENCES users,
 staff TEXT NOT NULL DEFAULT 'none' CHECK(staff IN ('none','admin','senior')),
 head INTEGER NOT NULL DEFAULT 0,
 media_tech INTEGER GENERATED ALWAYS AS (staff!='none') VIRTUAL,
 actor INTEGER REFERENCES users, since INTEGER NOT NULL, reason TEXT NOT NULL
);
INSERT INTO grants_new(user_id,staff,head,actor,since,reason)
 SELECT user_id,staff,head,actor,since,reason FROM grants;

-- Правила 008 и 018 зависят от grants. Восстанавливаем их в той же транзакции.
DROP TRIGGER desk_account_blocked;
DROP TABLE grants;
ALTER TABLE grants_new RENAME TO grants;
CREATE TRIGGER desk_staff_lost AFTER UPDATE OF staff ON grants
WHEN OLD.staff!='none' AND NEW.staff='none' BEGIN
 DELETE FROM desk_presence WHERE user_id=NEW.user_id;
END;
CREATE TRIGGER desk_unmarked_staff_lost BEFORE UPDATE OF staff ON grants
WHEN OLD.staff!='none' AND NEW.staff='none'
 AND NOT EXISTS(SELECT 1 FROM desk_presence WHERE user_id=NEW.user_id) BEGIN
 INSERT INTO desk_form_versions VALUES(NEW.user_id,1)
 ON CONFLICT(user_id) DO UPDATE SET version=version+1;
END;
CREATE TRIGGER desk_account_blocked AFTER INSERT ON restrictions
WHEN NEW.scope='account' AND NEW.ended IS NULL
 AND EXISTS(SELECT 1 FROM grants WHERE user_id=NEW.user_id AND staff!='none') BEGIN
 INSERT INTO desk_form_versions SELECT NEW.user_id,1
 WHERE NOT EXISTS(SELECT 1 FROM desk_presence WHERE user_id=NEW.user_id)
 ON CONFLICT(user_id) DO UPDATE SET version=version+1;
 DELETE FROM desk_presence WHERE user_id=NEW.user_id;
END;

-- Дизайн снова самостоятельный отдел. Старый «Прод» мог быть выбран явно,
-- поэтому не меняем его в анкетах. Сохраняем пользовательские справочники.
WITH departments AS (
 SELECT json_group_array(name) AS names FROM (
  SELECT value AS name,0 AS priority,key AS position FROM json_each('["Фотоотдел","Видеоотдел","Прод","Дизайн","SMM","VFX"]')
  UNION ALL
  SELECT j.value,1,j.key FROM settings s,json_each(s.data,'$.departments') j
  WHERE j.value NOT IN ('Фотоотдел','Видеоотдел','Прод','Дизайн','SMM','VFX')
  ORDER BY priority,position
 )
)
UPDATE settings SET version=version+1,data=json_set(data,'$.departments',json((SELECT names FROM departments)))
WHERE json_extract(data,'$.departments')!=(SELECT names FROM departments);

-- Только ник из проверенного initData текущего сеанса подходит для первичной сверки.
-- У сеансов прежнего выпуска и при подстановке имени из другого источника здесь NULL.
ALTER TABLE sessions ADD COLUMN signed_username TEXT;
CREATE TABLE directory_links (
 sheet_key TEXT PRIMARY KEY NOT NULL,
 telegram_id INTEGER UNIQUE NOT NULL REFERENCES users(telegram_id)
);
