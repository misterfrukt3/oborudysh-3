-- Общая версия условий остаётся в work_config. Старые события и снимки не переписываем.
CREATE TABLE work_retention (
  id INTEGER PRIMARY KEY REFERENCES work_config(id) CHECK(id=1),
  months INTEGER NOT NULL CHECK(typeof(months)='integer' AND months BETWEEN 1 AND 120)
);
INSERT INTO work_retention(id,months) VALUES(1,12);

-- После изменения срока или повторного открытия случая восстановление должно
-- отличить законное истечение срока от потери файла. Пикселей и ссылок здесь нет.
CREATE TABLE work_expired_photos (
  photo INTEGER PRIMARY KEY CHECK(photo>0),
  booking_id INTEGER NOT NULL, version INTEGER NOT NULL,
  started INTEGER NOT NULL CHECK(typeof(started)='integer'),
  months INTEGER NOT NULL CHECK(typeof(months)='integer' AND months BETWEEN 1 AND 120),
  removed INTEGER NOT NULL CHECK(typeof(removed)='integer' AND removed>=started),
  FOREIGN KEY(booking_id,version) REFERENCES work_events(booking_id,version)
);
-- В прежних базах у старого события мог остаться только номер снимка.
-- Эти пропуски по-прежнему проверяем по прежним условиям хранения.
CREATE TABLE work_legacy_gaps (
  photo INTEGER PRIMARY KEY CHECK(photo>0),
  booking_id INTEGER NOT NULL, version INTEGER NOT NULL,
  FOREIGN KEY(booking_id,version) REFERENCES work_events(booking_id,version)
);
INSERT INTO work_legacy_gaps(photo,booking_id,version)
SELECT f.value,e.booking_id,e.version FROM work_events e, json_each(e.detail,'$.photos') f
WHERE e.event IN ('submit','receive','studio','part','exchange','issue','extra') AND f.type='integer'
  AND NOT EXISTS (SELECT 1 FROM work_photos p WHERE p.id=f.value);

CREATE INDEX work_return_age ON work_events(
  CASE WHEN event IN ('receive','studio') THEN coalesce(json_extract(detail,'$.submittedAt'),at) ELSE at END
) WHERE event IN ('submit','receive','studio','part','exchange');
