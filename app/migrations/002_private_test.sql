-- Installed only in a new foundation DB. Real traffic is disabled until private activation.
CREATE TABLE test_guests (
  telegram_id INTEGER PRIMARY KEY,
  joined INTEGER NOT NULL,
  scenario TEXT NOT NULL CHECK(scenario IN ('match','manual','nick'))
);
CREATE TABLE telegram_inbox (
  bot_id INTEGER NOT NULL,
  update_id INTEGER NOT NULL,
  received INTEGER NOT NULL,
  done INTEGER,
  PRIMARY KEY(bot_id,update_id)
);
CREATE TABLE test_owner (singleton INTEGER PRIMARY KEY CHECK(singleton=1), bot_id INTEGER UNIQUE NOT NULL);
ALTER TABLE outbox ADD COLUMN next_attempt INTEGER NOT NULL DEFAULT 0;
ALTER TABLE outbox ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
