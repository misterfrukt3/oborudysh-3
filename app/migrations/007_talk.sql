-- Б5.4. Изолированная имитация доставки, без внешнего outbox.
CREATE TABLE talk_config (
 id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, data TEXT NOT NULL CHECK(json_valid(data))
);
INSERT INTO talk_config VALUES(1,1,'{
 "categories":[
   {"key":"app","title":"Проблема с приложением","recipients":[]},
   {"key":"registration","title":"Регистрация и доступ","recipients":[]},
   {"key":"equipment","title":"Оборудование","recipients":[]},
   {"key":"studios","title":"Студии","recipients":[]},
   {"key":"idea","title":"Предложение","recipients":[]},
   {"key":"complaint","title":"Жалоба на администратора","recipients":[]},
   {"key":"other","title":"Другой вопрос","recipients":[]}
 ],
 "templates":["Во сколько тебе удобно забрать технику?","Подойди, пожалуйста, в 626.","Напиши, когда будешь на месте.","Пришли, пожалуйста, фото.","Проверь, пожалуйста, весь комплект."],
 "warnMinutes":30,"urgentMinutes":120,"chatMonths":6,"appealMonths":6
}');
CREATE TABLE talk_threads (
 id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users,
 booking_id INTEGER UNIQUE REFERENCES bookings, related INTEGER REFERENCES bookings,
 topic TEXT NOT NULL, title TEXT NOT NULL, anonymous INTEGER NOT NULL CHECK(anonymous IN (0,1)),
 subject INTEGER REFERENCES users, origin TEXT NOT NULL CHECK(origin IN ('app','bot')),
 created INTEGER NOT NULL, assigned INTEGER REFERENCES users,
 attention TEXT NOT NULL DEFAULT 'waiting' CHECK(attention IN ('waiting','working','answered','none')),
 waiting INTEGER, closed INTEGER, closed_by INTEGER REFERENCES users, cycle INTEGER NOT NULL DEFAULT 0,
 version INTEGER NOT NULL DEFAULT 1,
 CHECK(NOT anonymous OR (booking_id IS NULL AND related IS NULL)),
 CHECK(booking_id IS NULL OR (subject IS NULL AND related IS NULL)),
 CHECK(topic<>'complaint' OR subject IS NOT NULL)
);
CREATE INDEX talk_author ON talk_threads(owner,id);
CREATE INDEX talk_tasks ON talk_threads(waiting,assigned) WHERE waiting IS NOT NULL;
CREATE TABLE talk_messages (
 id INTEGER PRIMARY KEY, public_id INTEGER NOT NULL UNIQUE, thread INTEGER NOT NULL REFERENCES talk_threads,
 sender INTEGER NOT NULL REFERENCES users, name TEXT NOT NULL, role TEXT NOT NULL,
 at INTEGER NOT NULL, body TEXT NOT NULL, private INTEGER NOT NULL CHECK(private IN (0,1)),
 reply INTEGER REFERENCES talk_messages, source TEXT NOT NULL CHECK(source IN ('app','bot'))
);
CREATE INDEX talk_history ON talk_messages(thread,id DESC);
CREATE TABLE talk_reads (
 user_id INTEGER NOT NULL REFERENCES users, message INTEGER NOT NULL REFERENCES talk_messages,
 at INTEGER NOT NULL, PRIMARY KEY(user_id,message)
);
CREATE TABLE talk_photos (
 id INTEGER PRIMARY KEY, message INTEGER NOT NULL REFERENCES talk_messages,
 slot INTEGER NOT NULL, sample INTEGER, delivered INTEGER, removed INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt INTEGER NOT NULL DEFAULT 0, UNIQUE(message,slot)
);
CREATE INDEX talk_photos_pending ON talk_photos(next_attempt) WHERE delivered IS NULL AND removed IS NULL;
CREATE TABLE talk_events (
 id INTEGER PRIMARY KEY, thread INTEGER NOT NULL REFERENCES talk_threads, actor INTEGER REFERENCES users,
 at INTEGER NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX talk_actions ON talk_events(thread,id);
CREATE TABLE talk_reviews (
 thread INTEGER NOT NULL REFERENCES talk_threads, cycle INTEGER NOT NULL, solved INTEGER NOT NULL CHECK(solved IN (0,1)),
 comment TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(thread,cycle)
);
-- One row per intended recipient. A NULL recipient records an unaddressed event, never a mass fallback.
CREATE TABLE talk_delivery (
 id INTEGER PRIMARY KEY, thread INTEGER NOT NULL REFERENCES talk_threads, message INTEGER REFERENCES talk_messages,
 event_key TEXT NOT NULL, recipient INTEGER REFERENCES users, audience TEXT NOT NULL CHECK(audience IN ('author','staff')),
 body TEXT NOT NULL, at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL DEFAULT 0,
 delivered INTEGER, UNIQUE(event_key,recipient)
);
CREATE INDEX talk_delivery_pending ON talk_delivery(next_attempt) WHERE delivered IS NULL;
CREATE INDEX talk_delivery_inbox ON talk_delivery(recipient,id DESC);
CREATE TABLE talk_broadcasts (
 id INTEGER PRIMARY KEY, actor INTEGER NOT NULL REFERENCES users, at INTEGER NOT NULL, sent INTEGER,
 version INTEGER NOT NULL DEFAULT 1, data TEXT NOT NULL, audience TEXT NOT NULL, excluded TEXT NOT NULL
);
CREATE TABLE talk_recipients (
 batch INTEGER NOT NULL REFERENCES talk_broadcasts, recipient INTEGER NOT NULL REFERENCES users,
 delivered INTEGER, attempts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(batch,recipient)
);
-- Only local tests inject failures through this table. It has no public mutation endpoint.
CREATE TABLE talk_faults (
 channel TEXT NOT NULL CHECK(channel IN ('bot','photo','broadcast')), target INTEGER NOT NULL,
 PRIMARY KEY(channel,target)
);
