-- Только цель ожидающего ответа бота. Номер сам по себе не даёт прав на просмотр.
CREATE TABLE telegram_booking_links (
  bot_id INTEGER NOT NULL, update_id INTEGER NOT NULL,
  booking INTEGER NOT NULL CHECK(booking BETWEEN 1 AND 9999999999999999),
  PRIMARY KEY (bot_id,update_id),
  FOREIGN KEY(bot_id,update_id) REFERENCES telegram_inbox(bot_id,update_id)
);
