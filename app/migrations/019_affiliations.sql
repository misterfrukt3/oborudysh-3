-- Были переименованы только отделы текущих профилей. Заявки, журнал и выданные права не меняются.
-- Версии профилей не увеличиваем, чтобы можно было исправить анкету, начатую до переименования.
UPDATE users
SET profile=json_set(profile,'$.unit',json((
  SELECT json_group_array(label) FROM (
    SELECT CASE e.value WHEN 'Дизайн' THEN 'Прод' ELSE e.value END AS label
    FROM json_each(profile,'$.unit') AS e
    GROUP BY label ORDER BY min(e.key)
  )
)))
WHERE EXISTS (SELECT 1 FROM json_each(profile,'$.unit') WHERE value='Дизайн');

UPDATE users
SET sheet_snapshot=json_set(sheet_snapshot,'$.unit',json((
  SELECT json_group_array(label) FROM (
    SELECT CASE e.value WHEN 'Дизайн' THEN 'Прод' ELSE e.value END AS label
    FROM json_each(sheet_snapshot,'$.unit') AS e
    GROUP BY label ORDER BY min(e.key)
  )
)))
WHERE EXISTS (SELECT 1 FROM json_each(sheet_snapshot,'$.unit') WHERE value='Дизайн');

UPDATE settings SET version=version+1
WHERE EXISTS (SELECT 1 FROM json_each(data,'$.departments') WHERE value='Дизайн')
   OR json_type(data,'$.faculties') IS NULL OR json_type(data,'$.squads') IS NULL
   OR (json_type(data,'$.sync.columns.faculty') IS NULL AND NOT EXISTS
    (SELECT 1 FROM json_each(data,'$.sync.columns') WHERE value='Факультет'))
   OR (json_type(data,'$.sync.columns.squad') IS NULL AND NOT EXISTS
    (SELECT 1 FROM json_each(data,'$.sync.columns') WHERE value='Отряд'));

UPDATE settings
SET data=json_set(data,'$.departments',json((
  SELECT json_group_array(label) FROM (
    SELECT CASE e.value WHEN 'Дизайн' THEN 'Прод' ELSE e.value END AS label
    FROM json_each(data,'$.departments') AS e
    GROUP BY label ORDER BY min(e.key)
  )
)))
WHERE EXISTS (SELECT 1 FROM json_each(data,'$.departments') WHERE value='Дизайн');

-- Сохраняем пользовательские справочники и привязки столбцов, если они уже есть.
UPDATE settings SET data=json_insert(
  data,
  '$.faculties',json('["Факультет визуальных технологий","Факультет прикладной оптики","Факультет медиасистем"]'),
  '$.squads',json('["Меридиан","Спектр","Маяк"]')
)
WHERE json_type(data,'$.faculties') IS NULL OR json_type(data,'$.squads') IS NULL;

-- Если такое имя уже занято, оставляем дополнительное поле без привязки.
UPDATE settings SET data=json_insert(data,'$.sync.columns.faculty','Факультет')
WHERE json_type(data,'$.sync.columns.faculty') IS NULL AND NOT EXISTS
    (SELECT 1 FROM json_each(data,'$.sync.columns') WHERE value='Факультет');
UPDATE settings SET data=json_insert(data,'$.sync.columns.squad','Отряд')
WHERE json_type(data,'$.sync.columns.squad') IS NULL AND NOT EXISTS
    (SELECT 1 FROM json_each(data,'$.sync.columns') WHERE value='Отряд');

-- Обновляем только неизменённый исходный учебный образец предыдущего выпуска.
-- Не подставляем вымышленные факультеты в изменённый список или в данные закрытого стенда.
UPDATE mock_sheet SET data='{"available":true,"complete":true,"header":["Ключ","Telegram ID","Ник","Фамилия","Имя","Отчество","Организации","Отделы","Уровень","Факультет","Отряд"],"rows":[["r01",83000000001,"demo_anna","Смирнова","Анна","",["Media BMSTU"],["Видеоотдел"],"Стажёр","",""],["r02",83000000999,"demo_polina","Чужакова","Алина","Петровна",["ССО"],[],"Активист","","Спектр"],["r05",83000000005,"demo_vetrova","Ветрова","Ирина","",["Media BMSTU"],["Прод"],"Активист","",""],["r06",83000000006,"demo_max","Яров","Максим","",["Media BMSTU"],["Фотоотдел"],"Стажёр","",""],["r07",83000000007,"demo_olga","Туманова","Ольга","",["Media BMSTU"],["Видеоотдел"],"Стажёр","",""],["r08",83000000008,"demo_sasha","Маяков","Александр","",["Media BMSTU"],["Фотоотдел"],"Стажёр","",""],["r09",83000000009,"demo_mark","Мирный","Марк","",["Media BMSTU"],["Media Tech"],"Стажёр","",""],["r10",83000000010,"demo_sonya","Ясная","София","",["Media BMSTU","СО"],["Media Tech","Видеоотдел"],"Активист","",""],["r11",83000000011,"demo_yura","Лесной","Юрий","",["СО","ССФ"],[],"СО/ССФ","Факультет визуальных технологий",""],["r13",83000000013,"demo_lev","Горный","Лев","",["СО"],[],"СО/ССФ","",""],["r14",83000000013,"demo_another","Клёнов","Тимур","",["ССФ"],[],"СО/ССФ","Факультет медиасистем",""]]}'
WHERE id=1 AND data='{"available":true,"complete":true,"header":["Ключ","Telegram ID","Ник","Фамилия","Имя","Отчество","Организации","Отделы","Уровень"],"rows":[["r01",83000000001,"demo_anna","Смирнова","Анна","",["Media BMSTU"],["Видеоотдел"],"Стажёр"],["r02",83000000999,"demo_polina","Чужакова","Алина","Петровна",["ССО"],[],"Активист"],["r05",83000000005,"demo_vetrova","Ветрова","Ирина","",["Media BMSTU"],["Дизайн"],"Активист"],["r06",83000000006,"demo_max","Яров","Максим","",["Media BMSTU"],["Фотоотдел"],"Стажёр"],["r07",83000000007,"demo_olga","Туманова","Ольга","",["Media BMSTU"],["Видеоотдел"],"Стажёр"],["r08",83000000008,"demo_sasha","Маяков","Александр","",["Media BMSTU"],["Фотоотдел"],"Стажёр"],["r09",83000000009,"demo_mark","Мирный","Марк","",["Media BMSTU"],["Media Tech"],"Стажёр"],["r10",83000000010,"demo_sonya","Ясная","София","",["Media BMSTU","СО"],["Media Tech","Видеоотдел"],"Активист"],["r11",83000000011,"demo_yura","Лесной","Юрий","",["СО","ССФ"],[],"СО/ССФ"],["r13",83000000013,"demo_lev","Горный","Лев","",["СО"],[],"СО/ССФ"],["r14",83000000013,"demo_another","Клёнов","Тимур","",["ССФ"],[],"СО/ССФ"]]}' AND NOT EXISTS (SELECT 1 FROM test_owner);
