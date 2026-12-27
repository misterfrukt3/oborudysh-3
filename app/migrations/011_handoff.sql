-- Нет доступа к настоящим каналам. Старший явно отмечает ручную проверку.
CREATE TABLE staff_channel_checks(
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users, created INTEGER NOT NULL,
 actor INTEGER NOT NULL REFERENCES users, done INTEGER, reviewer INTEGER REFERENCES users,
 generation INTEGER NOT NULL, superseded INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX one_channel_check ON staff_channel_checks(user_id) WHERE done IS NULL;
CREATE INDEX conversations_assigned ON talk_threads(assigned) WHERE closed IS NULL;
CREATE INDEX bookings_handoff ON bookings(opener,receiver,curator) WHERE closed_at IS NULL;
