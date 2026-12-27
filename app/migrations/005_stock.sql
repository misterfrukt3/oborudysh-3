-- Один учебный реестр. Модели и экземпляры имеют постоянные идентификаторы.
CREATE TABLE stock_categories (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
 icon TEXT NOT NULL DEFAULT 'other', position INTEGER NOT NULL DEFAULT 0,
 visible INTEGER NOT NULL DEFAULT 1, level TEXT NOT NULL DEFAULT 'СО/ССФ',
 fields TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(fields)), version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE models (
 id INTEGER PRIMARY KEY AUTOINCREMENT, category_id INTEGER NOT NULL REFERENCES stock_categories,
 name TEXT NOT NULL, full TEXT NOT NULL DEFAULT '', brand TEXT NOT NULL DEFAULT '',
 kind TEXT NOT NULL DEFAULT 'other' CHECK(kind IN ('camera','lens','battery','other')),
 level TEXT NOT NULL DEFAULT 'СО/ССФ', description TEXT NOT NULL DEFAULT '',
 photo TEXT NOT NULL DEFAULT '/art/equipment-other.svg', contents TEXT NOT NULL DEFAULT '',
 tags TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(tags)), specs TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(specs)),
 mount TEXT NOT NULL DEFAULT '', battery TEXT NOT NULL DEFAULT '', lens_included INTEGER NOT NULL DEFAULT 0,
 battery_included INTEGER NOT NULL DEFAULT 0, guide TEXT NOT NULL DEFAULT '', guide_url TEXT NOT NULL DEFAULT '',
 numbered INTEGER NOT NULL DEFAULT 1, rental_limit INTEGER NOT NULL DEFAULT 999999 CHECK(rental_limit BETWEEN 1 AND 999999),
 published INTEGER NOT NULL DEFAULT 0, archived INTEGER, removed INTEGER, version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX stock_group ON models(category_id,archived,removed);
CREATE TABLE units (
 id INTEGER PRIMARY KEY AUTOINCREMENT, model_id INTEGER NOT NULL REFERENCES models,
 number INTEGER NOT NULL CHECK(number BETWEEN 1 AND 999999), place TEXT NOT NULL DEFAULT 'Рубка',
 state TEXT NOT NULL DEFAULT 'ready' CHECK(state IN ('ready','fault','repair','retired')),
 serial TEXT NOT NULL DEFAULT '', inventory TEXT NOT NULL DEFAULT '', contents TEXT NOT NULL DEFAULT '',
 pinned TEXT NOT NULL DEFAULT '', pinned_photo TEXT NOT NULL DEFAULT '', photo TEXT NOT NULL DEFAULT '',
 purchased TEXT NOT NULL DEFAULT '', warranty TEXT NOT NULL DEFAULT '', cost INTEGER,
 missing INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, removed INTEGER
);
CREATE UNIQUE INDEX stock_number ON units(model_id,number) WHERE state!='retired' AND removed IS NULL;
CREATE UNIQUE INDEX stock_inventory ON units(inventory COLLATE NOCASE) WHERE inventory!='' AND removed IS NULL;
CREATE UNIQUE INDEX stock_serial ON units(serial COLLATE NOCASE) WHERE serial!='' AND removed IS NULL;
CREATE INDEX stock_member ON units(model_id,state,missing);
CREATE INDEX stock_receipt ON holdings(received,unit_id);
CREATE TABLE stock_blocks (
 id INTEGER PRIMARY KEY AUTOINCREMENT, model_id INTEGER REFERENCES models,
 category_id INTEGER REFERENCES stock_categories, starts INTEGER NOT NULL, until_at INTEGER,
 reason TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, actor INTEGER NOT NULL REFERENCES users,
 created INTEGER NOT NULL, ended INTEGER, opened_by INTEGER REFERENCES users, announced INTEGER,
 CHECK((model_id IS NULL)!=(category_id IS NULL)), CHECK(until_at IS NULL OR until_at>starts)
);
CREATE INDEX stock_closed ON stock_blocks(starts,until_at) WHERE ended IS NULL;
CREATE TABLE stock_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, model_id INTEGER REFERENCES models, unit_id INTEGER REFERENCES units,
 number INTEGER, actor INTEGER REFERENCES users, at INTEGER NOT NULL, event TEXT NOT NULL,
 booking_id INTEGER REFERENCES bookings, note TEXT NOT NULL DEFAULT '', photo TEXT NOT NULL DEFAULT '',
 detail TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(detail))
);
CREATE INDEX stock_log ON stock_events(unit_id,id DESC);
CREATE INDEX stock_model_log ON stock_events(model_id,id DESC);
CREATE TABLE stock_faults (
 id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL REFERENCES units, booking_id INTEGER REFERENCES bookings,
 actor INTEGER REFERENCES users, opened INTEGER NOT NULL, reason TEXT NOT NULL, photo TEXT NOT NULL DEFAULT '',
 closed INTEGER, result TEXT, resolved_by INTEGER REFERENCES users
);
CREATE INDEX stock_open_fault ON stock_faults(unit_id) WHERE closed IS NULL;
CREATE TABLE stock_repairs (
 id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL REFERENCES units, booking_id INTEGER REFERENCES bookings,
 fault TEXT NOT NULL, photo TEXT NOT NULL DEFAULT '', discovered INTEGER NOT NULL,
 responsible INTEGER REFERENCES users, destination TEXT NOT NULL, expected INTEGER, cost INTEGER,
 actor INTEGER NOT NULL REFERENCES users, sent INTEGER NOT NULL, result TEXT NOT NULL DEFAULT '',
 note TEXT NOT NULL DEFAULT '', finished INTEGER, checked_by INTEGER REFERENCES users
);
CREATE UNIQUE INDEX stock_repair_active ON stock_repairs(unit_id) WHERE finished IS NULL;
CREATE TABLE stock_maintenance (id INTEGER PRIMARY KEY CHECK(id=1), last_reminder INTEGER NOT NULL);
INSERT INTO stock_maintenance SELECT 1,min(created) FROM documents;

-- Снимок маркировки делается на границе операции. Смена наклейки не меняет прошлые выдачи.
CREATE TRIGGER stock_issue AFTER INSERT ON holdings BEGIN
 INSERT INTO stock_events(model_id,unit_id,number,actor,at,event,booking_id,detail)
 SELECT u.model_id,u.id,u.number,NEW.issuer,NEW.issued,
 CASE WHEN json_extract(NEW.data,'$.replaces') IS NOT NULL THEN 'Выдано взамен' ELSE 'Выдано' END,NEW.booking_id,
 json_object('holding',NEW.id,'contents',coalesce(nullif(u.contents,''),m.contents),'pinned',u.pinned,
 'pinnedPhoto',u.pinned_photo,'model',m.name,'condition',json_extract(NEW.data,'$.condition'),
 'left',json_extract(NEW.data,'$.left'),'replaces',json_extract(NEW.data,'$.replaces'))
 FROM units u JOIN models m ON m.id=u.model_id WHERE u.id=NEW.unit_id;
END;
CREATE TRIGGER stock_received AFTER UPDATE OF received ON holdings
 WHEN OLD.received IS NULL AND NEW.received IS NOT NULL BEGIN
 INSERT INTO stock_events(model_id,unit_id,number,actor,at,event,booking_id,detail)
 SELECT u.model_id,u.id,u.number,coalesce(NEW.receiver,json_extract(NEW.data,'$.lostBy')),NEW.received,
 CASE WHEN json_extract(NEW.data,'$.lost')=1 AND NEW.receiver IS NULL THEN 'Подтверждена утрата'
 WHEN json_extract(NEW.data,'$.exchange') IS NOT NULL THEN 'Принято при обмене'
 WHEN EXISTS (SELECT 1 FROM holdings WHERE booking_id=NEW.booking_id AND received IS NULL)
 THEN 'Частичный возврат' ELSE 'Принято' END,NEW.booking_id,json_object('holding',NEW.id)
 FROM units u WHERE u.id=NEW.unit_id;
END;
CREATE TRIGGER stock_exchange AFTER UPDATE OF booking_id ON holdings WHEN OLD.booking_id!=NEW.booking_id BEGIN
 INSERT INTO stock_events(model_id,unit_id,number,actor,at,event,booking_id,detail)
 SELECT u.model_id,u.id,u.number,json_extract(NEW.data,'$.transferBy'),
 coalesce(json_extract(NEW.data,'$.transferAt'),NEW.issued),'Перенос между заявками',NEW.booking_id,
 json_object('holding',NEW.id,'previous',OLD.booking_id) FROM units u WHERE u.id=NEW.unit_id;
END;

INSERT INTO stock_categories(id,name,icon,position,fields) VALUES
 (1,'Камеры','camera',10,'["Матрица","Разрешение","Частота кадров"]'),
 (2,'Объективы','lens',20,'["Фокусное расстояние","Светосила","Стабилизация","Диаметр фильтра"]'),
 (3,'Питание','battery',30,'["Тип","Ёмкость","Совместимые камеры","Напряжение"]'),
 (4,'Звук','audio',40,'["Тип","Подключение"]'), (5,'Свет','light',50,'["Мощность","Температура"]'),
 (6,'Штативы и крепления','stand',60,'["Высота","Нагрузка"]'),
 (7,'Память и кабели','other',70,'["Объём","Разъём"]');

-- Названия для проверки поиска. Состав и количество учебные, физического наличия не подтверждают.
INSERT INTO models(id,category_id,name,full,brand,kind,level,description,contents,tags,specs,mount,battery,
 lens_included,battery_included,rental_limit,guide,published) VALUES
 (1,1,'Sony α7 IV','Sony Alpha 7 IV · ILCE-7M4','Sony','camera','Стажёр','Универсальная камера для интервью и репортажа. Подбери объектив.','Камера, крышка, ремень и один аккумулятор','["A7M4","Сони","альфа","A7 IV","A74","4К"]','{"Матрица":"Полный кадр","Разрешение":"4K","Частота кадров":"60 к/с"}','Sony E','NP-FZ100',0,1,2,'Перед сменой объектива выключи камеру. Проверь заряд и свободное место на карте.',1),
 (2,2,'Sony 24–70 мм','Sony FE 24–70 mm F2.8 GM','Sony','lens','СО/ССФ','Стандартный зум для камер с байонетом Sony E.','Объектив, две крышки, бленда','["24-70","Сони","стекло","зум"]','{"Фокусное расстояние":"24–70 мм","Светосила":"f/2.8","Стабилизация":"Нет","Диаметр фильтра":"82 мм"}','Sony E','',0,0,3,'',1),
 (3,3,'Sony NP-FZ100','Аккумулятор Sony NP-FZ100','Sony','battery','СО/ССФ','Запасное питание для камер серии Alpha.','Один аккумулятор','["батарейка","аккум","Сони"]','{"Тип":"Li-ion","Ёмкость":"2280 мА·ч","Совместимые камеры":"α7 IV, α7S III","Напряжение":"7,2 В"}','','NP-FZ100',0,0,5,'',1),
 (4,1,'Sony α7S III','Sony Alpha 7S III · ILCE-7SM3','Sony','camera','Активист','Камера для видео при слабом освещении.','Камера, ремень, аккумулятор','["A7S3","Сони","4К"]','{"Матрица":"Полный кадр","Разрешение":"4K","Частота кадров":"120 к/с"}','Sony E','NP-FZ100',0,1,1,'',1),
 (5,1,'Canon EOS 250D','Canon EOS 250D Kit 18–55 mm','Canon','camera','СО/ССФ','Камера с комплектным объективом.','Камера, объектив 18–55 мм и аккумулятор','["Кэнон","Канон","зеркалка","кит","4К"]','{"Матрица":"APS-C","Разрешение":"4K","Частота кадров":"25 к/с"}','Canon EF-S','LP-E17',1,1,2,'',1),
 (6,4,'DJI Mic 2','DJI Mic 2 · радиосистема','DJI','other','СО/ССФ','Два микрофона для беседы в кадре.','Два передатчика, приёмник и кейс','["петля","петличка","петлички","петличный микрофон","радиопетля"]','{"Тип":"Беспроводные петличные микрофоны","Подключение":"3,5 мм"}','','',0,0,3,'Закрепи микрофон на одежде так, чтобы капсюль не касался ткани. Запиши пробу голоса.',1),
 (7,4,'Zoom H5','Портативный рекордер Zoom H5','Zoom','other','Стажёр','Запись голоса и звука с пульта.','Рекордер с капсюлем и ветрозащитой','["зум","диктофон","рекордер"]','{"Подключение":"XLR"}','','',0,0,2,'',1),
 (8,5,'amaran PT4c','Пара световых трубок amaran PT4c','amaran','other','Стажёр','Неделимый комплект для подсветки фона.','Две световые трубки и одна длинная сумка','["трубки","палка","амаран","RGB"]','{"Световых трубок": "2","Длинных сумок":"1"}','','',0,0,2,'Трубки и длинную сумку выдают и принимают вместе.',1),
 (9,5,'amaran 100d','Моноблок amaran 100d','amaran','other','СО/ССФ','Постоянный свет для интервью.','Прибор, рефлектор, блок питания, кабель','["свет","амаран"]','{"Мощность":"100 Вт","Температура":"5600 K"}','','',0,0,3,'',1),
 (10,6,'Штатив Manfrotto','Видеоштатив Manfrotto с головкой','Manfrotto','other','СО/ССФ','Опора для статичной съёмки.','Штатив, площадка и чехол','["тренога","трипод"]','{"Высота":"165 см"}','','',0,0,4,'',1),
 (11,7,'SD 128 GB','Карта памяти SDXC 128 GB','Lexar','other','СО/ССФ','Карта памяти для фото и видео.','Карта в футляре','["флешка","карточка","эсди","128 гб"]','{"Объём":"128 ГБ"}','','',0,0,3,'',1),
 (12,7,'T7 1 ТБ','Внешний SSD Samsung T7 1 ТБ','Samsung','other','СО/ССФ','Накопитель для переноса материала.','SSD и кабель USB-C','["ссд","диск","т7","1tb"]','{"Объём":"1 ТБ","Разъём":"USB-C"}','','',0,0,2,'',1),
 (13,7,'Картридер','Картридер USB-C для SD','Ugreen','other','СО/ССФ','Перенос данных на компьютер.','Один картридер','["ридер","card reader"]','{"Разъём":"USB-C"}','','',0,0,2,'',1),
 (14,6,'Стойка 260 см','Стойка для света 260 см','Falcon Eyes','other','СО/ССФ','Для моноблоков и модификаторов.','Одна стойка','["журавль","штатив для света"]','{"Высота":"260 см"}','','',0,0,8,'',1),
 (15,1,'Sony FX6','Кинокамера Sony FX6','Sony','camera','special','Камера для работы съёмочной группы.','Камера, рукоятка и монитор','["Сони","кино","4К"]','{"Матрица":"Полный кадр","Разрешение":"4K"}','Sony E','BP-U',0,0,1,'',1),
 (16,4,'Звуковой пульт','Учебный многоканальный пульт','Soundcraft','other','senior','Пульт для записи концертов.','Пульт, кейс и кабель питания','["микшер","консоль"]','{"Подключение":"XLR"}','','',0,0,1,'',1),
 (17,2,'Canon 50 мм','Canon EF 50 mm f/1.8','Canon','lens','СО/ССФ','Портретный объектив.','Объектив и крышки','["Кэнон","полтинник","фикс"]','{"Фокусное расстояние":"50 мм","Светосила":"f/1.8"}','Canon EF-S','',0,0,2,'',1),
 (18,3,'Canon LP-E17','Аккумулятор Canon LP-E17','Canon','battery','СО/ССФ','Запасной аккумулятор.','Один аккумулятор','["Канон","аккум"]','{"Тип":"Li-ion","Совместимые камеры":"EOS 250D"}','','LP-E17',0,0,3,'',1),
 (19,7,'Кабель HDMI','Кабель HDMI 2 м','Учебный','other','СО/ССФ','Без индивидуальных наклеек.','Один кабель','["провод","ашдими"]','{"Разъём":"HDMI"}','','',0,0,6,'',1),
 (20,2,'Учебный объектив','Объектив для проверки совместимости','Учебный','lens','СО/ССФ','Байонет ещё не указан. Уточни у куратора.','Объектив и крышка','["неизвестный байонет"]','{}','','',0,0,1,'',1);
UPDATE models SET photo='/art/equipment-' || (SELECT icon FROM stock_categories WHERE id=category_id) || '.svg';
UPDATE models SET numbered=0 WHERE id=19;
WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<16),
 labels AS (SELECT m.id AS mid, n FROM models m CROSS JOIN seq
 WHERE CASE m.id WHEN 11 THEN n BETWEEN 5 AND 16 WHEN 12 THEN n BETWEEN 3 AND 7 WHEN 13 THEN n<=6
 ELSE n<=m.rental_limit END)
INSERT INTO units(model_id,number,place,inventory,serial)
 SELECT mid,n,'Рубка · шкаф '||((mid-1)/5+1),printf('УЧ-%02d-%02d',mid,n),printf('DEMO-%02d-%02d',mid,n)
 FROM labels ORDER BY mid,n;
INSERT INTO stock_events(model_id,unit_id,number,at,event)
 SELECT model_id,id,number,(SELECT min(created) FROM documents),'Добавлен экземпляр' FROM units;
INSERT INTO kits(id,user_id,name,description,items,published) VALUES
 (1,NULL,'Интервью','Два голоса, камера на штативе и мягкий свет.','{"1":1,"2":1,"6":1,"9":1,"10":1,"14":1}',1),
 (2,NULL,'Репортаж','Мобильная съёмка с запасом питания.','{"1":1,"2":1,"3":2,"6":1,"11":1}',1),
 (3,NULL,'Запись лекции','Камера с объективом, штатив и запись голоса.','{"5":1,"6":1,"10":1,"11":1}',1);
