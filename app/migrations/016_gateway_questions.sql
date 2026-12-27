-- State for a private question started by an invited tester. Neither table is
-- part of the role selector, service inbox, or an administrative export.
CREATE TABLE telegram_question_draft (
    telegram_id INTEGER PRIMARY KEY REFERENCES test_guests(telegram_id),
    nonce TEXT NOT NULL,
    data TEXT NOT NULL CHECK(json_valid(data)),
    expires INTEGER NOT NULL
);
CREATE TABLE telegram_question_queue (
    id INTEGER PRIMARY KEY,
    telegram_id INTEGER NOT NULL REFERENCES test_guests(telegram_id),
    update_id INTEGER UNIQUE,
    delivery INTEGER UNIQUE REFERENCES talk_delivery(id),
    prompt TEXT CHECK(prompt IS NULL OR json_valid(prompt)),
    nonce TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt INTEGER NOT NULL DEFAULT 0,
    delivered INTEGER,
    discarded INTEGER,
    CHECK((update_id IS NULL) <> (delivery IS NULL))
);
CREATE INDEX telegram_question_pending ON telegram_question_queue(telegram_id,id)
    WHERE delivered IS NULL AND discarded IS NULL;

-- Bind only dialogues explicitly started in this test bot. The Mini App's
-- simulated bot, broadcasts and ordinary application questions stay local.
CREATE TABLE telegram_question_links (
    thread INTEGER PRIMARY KEY REFERENCES talk_threads(id),
    telegram_id INTEGER NOT NULL REFERENCES test_guests(telegram_id)
);
CREATE TRIGGER telegram_author_answer AFTER INSERT ON talk_delivery
WHEN NEW.audience='author' AND (NEW.message IS NOT NULL OR NEW.event_key LIKE 'close:%')
BEGIN
    INSERT OR IGNORE INTO telegram_question_queue(telegram_id,delivery)
         SELECT link.telegram_id,NEW.id FROM telegram_question_links link
         JOIN users u ON u.telegram_id=link.telegram_id
         JOIN talk_threads t ON t.id=link.thread AND t.owner=u.id
         WHERE t.id=NEW.thread AND NEW.recipient=u.id AND t.booking_id IS NULL AND t.origin='bot';
END;
