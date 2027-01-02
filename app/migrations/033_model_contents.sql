-- Состав привязан к модели. Принадлежности не получают собственных
-- паспортов, строк брони или номеров выдачи.
CREATE TABLE model_contents (
 model_id INTEGER PRIMARY KEY REFERENCES models(id) ON DELETE CASCADE,
 parts TEXT NOT NULL CHECK(json_valid(parts) AND json_type(parts)='array'
                          AND json_array_length(parts) BETWEEN 1 AND 20)
);

-- Учебный комплект из 005. Наклейки и старый состав позволяют узнать его
-- после переименования и исключить чужую модель №8 в отдельной установке.
INSERT INTO model_contents(model_id,parts)
SELECT m.id,'[{"name":"Световая трубка","quantity":2},{"name":"Длинная сумка","quantity":1}]'
FROM models m
WHERE m.id=8 AND m.removed IS NULL AND m.contents='Две световые трубки и одна длинная сумка'
 AND EXISTS (SELECT 1 FROM units u WHERE u.model_id=m.id
             AND u.serial IN ('DEMO-08-01','DEMO-08-02'));
