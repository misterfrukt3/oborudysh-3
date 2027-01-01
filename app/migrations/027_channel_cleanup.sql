-- Only new withdrawals with a known binding can start automatic removal.
-- The open parent check continues to gate publication until every slot is clear.
CREATE TABLE staff_channel_cleanup (
    check_id INTEGER NOT NULL REFERENCES staff_channel_checks(id),
    slot TEXT NOT NULL CHECK(slot IN ('work','history','media') OR slot GLOB 'work:[0-9]*'),
    channel INTEGER NOT NULL CHECK(channel<0),
    bot_id INTEGER NOT NULL CHECK(bot_id>0),
    member INTEGER NOT NULL CHECK(member>0),
    state TEXT NOT NULL CHECK(state IN ('pending','removing','clear','manual')) DEFAULT 'pending',
    started INTEGER,
    result TEXT,
    PRIMARY KEY(check_id,slot),
    UNIQUE(check_id,channel),
    CHECK(state!='removing' OR started IS NOT NULL),
    CHECK((state IN ('manual','clear'))=(result IS NOT NULL))
);
CREATE INDEX staff_channel_cleanup_due ON staff_channel_cleanup(check_id,slot)
    WHERE state IN ('pending','removing');
