-- Persist only the command and invited sender, never a whole chat message or a start link.
ALTER TABLE telegram_inbox ADD COLUMN intent TEXT CHECK(intent IN ('start','membersync'));
ALTER TABLE telegram_inbox ADD COLUMN telegram_id INTEGER REFERENCES test_guests(telegram_id);
CREATE TABLE telegram_cursor (
  bot_id INTEGER PRIMARY KEY,
  next_offset INTEGER NOT NULL,
  recorded INTEGER NOT NULL
);
CREATE TABLE telegram_welcome (
  id INTEGER PRIMARY KEY,
  bot_id INTEGER NOT NULL,
  update_id INTEGER NOT NULL,
  telegram_id INTEGER NOT NULL REFERENCES test_guests(telegram_id),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt INTEGER NOT NULL DEFAULT 0,
  delivered INTEGER,
  discarded INTEGER,
  UNIQUE(bot_id,update_id),
  FOREIGN KEY(bot_id,update_id) REFERENCES telegram_inbox(bot_id,update_id)
);
CREATE INDEX telegram_pending ON telegram_inbox(bot_id,done,update_id);
CREATE INDEX welcome_pending ON telegram_welcome(delivered,discarded,next_attempt);
