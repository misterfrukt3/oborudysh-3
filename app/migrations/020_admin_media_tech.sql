-- Media Tech назначается администраторам через grants. Отделом этот признак не является.
-- В текущем профиле сохраняем все остальные отделы в исходном порядке.
-- Если других отделов нет, новый выбирает сам человек. Анкеты и журнал неизменны.
UPDATE users SET profile=json_set(profile,'$.unit',json((
  SELECT json_group_array(value) FROM json_each(profile,'$.unit')
  WHERE lower(replace(value,' ','')) != 'mediatech'
)))
WHERE EXISTS (SELECT 1 FROM json_each(profile,'$.unit') WHERE lower(replace(value,' ','')) = 'mediatech');

UPDATE users SET sheet_snapshot=json_set(sheet_snapshot,'$.unit',json((
  SELECT json_group_array(value) FROM json_each(sheet_snapshot,'$.unit')
  WHERE lower(replace(value,' ','')) != 'mediatech'
)))
WHERE EXISTS (SELECT 1 FROM json_each(sheet_snapshot,'$.unit') WHERE lower(replace(value,' ','')) = 'mediatech');

UPDATE settings SET version=version+1, data=json_set(data,'$.departments',json((
  SELECT json_group_array(value) FROM json_each(data,'$.departments')
  WHERE lower(replace(value,' ','')) != 'mediatech'
)))
WHERE EXISTS (SELECT 1 FROM json_each(data,'$.departments') WHERE lower(replace(value,' ','')) = 'mediatech');

-- Обновляем только исходную учебную таблицу на Mac. Не трогаем приглашённых участников.
UPDATE mock_sheet SET data=json_set(data,'$.rows[6][7]',json('["Видеоотдел"]'),'$.rows[7][7]',json('["Видеоотдел"]'))
WHERE id=1 AND NOT EXISTS (SELECT 1 FROM test_owner) AND data='{"available":true,"complete":true,"header":["Ключ","Telegram ID","Ник","Фамилия","Имя","Отчество","Организации","Отделы","Уровень","Факультет","Отряд"],"rows":[["r01",83000000001,"demo_anna","Смирнова","Анна","",["Media BMSTU"],["Видеоотдел"],"Стажёр","",""],["r02",83000000999,"demo_polina","Чужакова","Алина","Петровна",["ССО"],[],"Активист","","Спектр"],["r05",83000000005,"demo_vetrova","Ветрова","Ирина","",["Media BMSTU"],["Прод"],"Активист","",""],["r06",83000000006,"demo_max","Яров","Максим","",["Media BMSTU"],["Фотоотдел"],"Стажёр","",""],["r07",83000000007,"demo_olga","Туманова","Ольга","",["Media BMSTU"],["Видеоотдел"],"Стажёр","",""],["r08",83000000008,"demo_sasha","Маяков","Александр","",["Media BMSTU"],["Фотоотдел"],"Стажёр","",""],["r09",83000000009,"demo_mark","Мирный","Марк","",["Media BMSTU"],["Media Tech"],"Стажёр","",""],["r10",83000000010,"demo_sonya","Ясная","София","",["Media BMSTU","СО"],["Media Tech","Видеоотдел"],"Активист","",""],["r11",83000000011,"demo_yura","Лесной","Юрий","",["СО","ССФ"],[],"СО/ССФ","Факультет визуальных технологий",""],["r13",83000000013,"demo_lev","Горный","Лев","",["СО"],[],"СО/ССФ","",""],["r14",83000000013,"demo_another","Клёнов","Тимур","",["ССФ"],[],"СО/ССФ","Факультет медиасистем",""]]}';
