-- Only a newly initialised instance may connect external services.
-- Store no token, endpoint, credential or HTTP parameters in the database.
CREATE TABLE connected_instance (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), bot_id INTEGER NOT NULL UNIQUE,
 work INTEGER CHECK(work<0), history INTEGER CHECK(history<0), media INTEGER CHECK(media<0),
 created INTEGER NOT NULL, CHECK(work IS NULL OR work IS NOT history),
 CHECK(media IS NULL OR (media IS NOT work AND media IS NOT history))
);

-- One durable receipt per operation. The Telegram bot is bound to the entire database.
-- A pending request changes state before leaving the transaction. An interrupted
-- send is reviewed without replaying an action with an unknown outcome.
CREATE TABLE bot_delivery (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
 chat INTEGER NOT NULL, owner INTEGER REFERENCES users(id), gate TEXT NOT NULL,
 body TEXT NOT NULL CHECK(json_valid(body)), created INTEGER NOT NULL, expires INTEGER,
 status TEXT NOT NULL CHECK(status IN ('waiting','sending','sent','skipped','check','failed')) DEFAULT 'waiting',
 attempts INTEGER NOT NULL DEFAULT 0, not_before INTEGER NOT NULL DEFAULT 0, claimed INTEGER,
 message INTEGER, sent INTEGER, error TEXT,
 CHECK((status='sending')=(claimed IS NOT NULL)), CHECK((status='sent')=(sent IS NOT NULL))
);
CREATE INDEX bot_due ON bot_delivery(not_before,id) WHERE status='waiting';
CREATE INDEX bot_check ON bot_delivery(status,id) WHERE status IN ('sending','check','failed');
CREATE INDEX bot_dest ON bot_delivery(chat,id) WHERE status IN ('waiting','sending');
CREATE INDEX bot_messages ON bot_delivery(chat,message) WHERE message IS NOT NULL;
CREATE INDEX bot_card_checks ON bot_delivery(chat,json_extract(body,'$.number'))
 WHERE kind='card' AND status IN ('sending','check');
CREATE TABLE bot_cards (
 chat INTEGER NOT NULL, booking INTEGER NOT NULL REFERENCES bookings(id),
 message INTEGER NOT NULL, version INTEGER NOT NULL, generation INTEGER NOT NULL,
 PRIMARY KEY(chat,booking), UNIQUE(chat,message)
);
CREATE TABLE bot_choices (
 token TEXT PRIMARY KEY, telegram_id INTEGER NOT NULL REFERENCES test_guests(telegram_id),
 options TEXT NOT NULL CHECK(json_valid(options)), expires INTEGER NOT NULL
);
CREATE INDEX bot_choices_expiry ON bot_choices(expires);

-- Service jobs have a separate lease. Neither SQLite nor polling waits for Google.
CREATE TABLE bot_exchange (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, owner INTEGER REFERENCES users(id),
 kind TEXT NOT NULL CHECK(kind IN ('membersync','scoresync')),
 scope INTEGER REFERENCES users(id), scope_version INTEGER,
 created INTEGER NOT NULL, started INTEGER, finished INTEGER, result TEXT CHECK(json_valid(result))
);
CREATE INDEX bot_exchange_pending ON bot_exchange(started,id) WHERE finished IS NULL;
