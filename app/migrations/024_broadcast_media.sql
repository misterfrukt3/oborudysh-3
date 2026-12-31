-- A single short-lived, sanitized JPEG per upload. Audience rows and transport
-- receipts only reference the approved batch, never duplicate the image.
CREATE TABLE broadcast_media (
 id INTEGER PRIMARY KEY CHECK(id>=200000000000000 AND id<300000000000000),
 owner INTEGER NOT NULL REFERENCES users(id),
 added INTEGER NOT NULL,
 expires INTEGER NOT NULL CHECK(expires>added),
 batch INTEGER REFERENCES talk_broadcasts(id),
 fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
 picture BLOB NOT NULL CHECK(typeof(picture)='blob' AND length(picture) BETWEEN 1 AND 1425000)
);
CREATE INDEX broadcast_media_expiry ON broadcast_media(expires);
CREATE INDEX broadcast_media_batch ON broadcast_media(batch);
