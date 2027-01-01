-- Photographs published by a senior in the member help section.
-- Public references never become valid again after the attachment is removed.
CREATE TABLE help_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    picture BLOB NOT NULL,
    fingerprint TEXT NOT NULL
);
