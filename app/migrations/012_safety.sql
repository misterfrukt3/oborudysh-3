-- Метаданные проверок. Сами снимки и описи хранятся вне каталога HTTP.
CREATE TABLE safety_state (
 id INTEGER PRIMARY KEY CHECK(id=1), due INTEGER NOT NULL,
 last_manual TEXT, last_weekly TEXT, failed INTEGER
);
INSERT INTO safety_state(id,due) SELECT 1,min(created)+604800 FROM documents;
