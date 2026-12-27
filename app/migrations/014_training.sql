-- Используется только в автономном режиме с вымышленными аккаунтами.
CREATE TABLE training (
 id INTEGER PRIMARY KEY CHECK(id=1), offset_sec INTEGER NOT NULL DEFAULT 0,
 version INTEGER NOT NULL DEFAULT 1, generation TEXT NOT NULL
);
INSERT INTO training(id,generation) VALUES(1,lower(hex(randomblob(16))));
