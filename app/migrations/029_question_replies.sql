-- A private reply may address only a message this instance delivered to the author.
-- Do not infer a thread number from the message text supplied by an update.
CREATE TABLE telegram_question_receipts (
    telegram_id INTEGER NOT NULL REFERENCES test_guests(telegram_id),
    message INTEGER NOT NULL CHECK(message > 0),
    thread INTEGER NOT NULL REFERENCES telegram_question_links(thread) ON DELETE CASCADE,
    PRIMARY KEY (telegram_id,message)
);
CREATE INDEX telegram_question_receipts_thread ON telegram_question_receipts(thread);

-- A link is explicit in the invited test version. Ordinary simulations never have one.
CREATE TRIGGER telegram_app_answer AFTER INSERT ON talk_delivery
WHEN NEW.audience='author' AND (NEW.message IS NOT NULL OR NEW.event_key LIKE 'close:%')
BEGIN
    INSERT OR IGNORE INTO telegram_question_queue(telegram_id,delivery)
        SELECT l.telegram_id,NEW.id FROM telegram_question_links l
        JOIN users u ON u.telegram_id=l.telegram_id
        JOIN talk_threads t ON t.id=l.thread AND t.owner=u.id
        WHERE t.id=NEW.thread AND NEW.recipient=u.id AND t.booking_id IS NULL AND t.origin='app';
END;
