-- Старые снимки без однозначной привязки не подставляем в новые обмены.
-- Ранее подтверждённые кадры остаются у своего события, черновики истекают как обычно.
ALTER TABLE work_photos ADD COLUMN exchange_holding INTEGER REFERENCES holdings(id)
    CHECK (exchange_holding IS NULL OR purpose='exchange');
DROP INDEX work_staged;
CREATE UNIQUE INDEX work_staged ON work_photos(
    booking_id,owner,purpose,coalesce(exchange_holding,0),fingerprint
) WHERE attached IS NULL;
