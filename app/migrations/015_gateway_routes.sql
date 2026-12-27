-- Версия 013 уже хранит число для каждого ожидающего перехода. Оставляем
-- существующие строки без изменений, в том числе ссылки из календаря.
CREATE TABLE telegram_route_kinds (
    bot_id INTEGER NOT NULL,
    update_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN
        ('model','studio','chat','talk','work','review','people','problems','amend')),
    PRIMARY KEY (bot_id,update_id),
    FOREIGN KEY (bot_id,update_id)
        REFERENCES telegram_booking_links(bot_id,update_id) ON DELETE CASCADE
);

CREATE VIEW telegram_link_targets AS
    SELECT l.bot_id,l.update_id,coalesce(k.kind,'booking') AS kind,l.booking AS object_no
    FROM telegram_booking_links l LEFT JOIN telegram_route_kinds k USING(bot_id,update_id);
