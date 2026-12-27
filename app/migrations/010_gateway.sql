-- Персональное меню актуализируется при каждом подключении того же тестового бота.
-- Адрес берётся из действующего шлюза. Здесь храним только состояние доставки.
CREATE TABLE telegram_menu (
  telegram_id INTEGER PRIMARY KEY REFERENCES test_guests(telegram_id),
  generation INTEGER NOT NULL DEFAULT 1,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt INTEGER NOT NULL DEFAULT 0,
  delivered INTEGER,
  discarded INTEGER
);
CREATE INDEX telegram_menu_ready ON telegram_menu(next_attempt,telegram_id)
  WHERE delivered IS NULL AND discarded IS NULL;
CREATE INDEX telegram_welcome_private ON telegram_welcome(telegram_id,id)
  WHERE delivered IS NULL AND discarded IS NULL;
CREATE INDEX outbox_private ON outbox(recipient,id)
  WHERE delivered IS NULL AND discarded IS NULL;
