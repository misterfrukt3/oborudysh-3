-- Existing test pictures continue to use talk_photos.sample. Real uploads are private
-- until the message, its public photo identifier and this link commit together.
CREATE TABLE talk_media_route (
  id INTEGER PRIMARY KEY CHECK(id=1), channel INTEGER CHECK(channel < 0)
);
CREATE TABLE talk_media (
  id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users,
  booking INTEGER REFERENCES bookings, thread INTEGER REFERENCES talk_threads,
  private INTEGER NOT NULL CHECK(private IN (0,1)), added INTEGER NOT NULL,
  photo INTEGER UNIQUE REFERENCES talk_photos ON DELETE CASCADE,
  fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
  picture BLOB CHECK(picture IS NULL OR (typeof(picture)='blob' AND length(picture) BETWEEN 1 AND 1425000)),
  channel INTEGER CHECK(channel < 0), remote_id INTEGER, remote_file TEXT, secret TEXT,
  state TEXT NOT NULL DEFAULT 'ready' CHECK(state IN ('ready','sending','review','stored','lost')),
  started INTEGER,
  CHECK(booking IS NULL OR thread IS NULL),
  CHECK(photo IS NULL OR booking IS NOT NULL OR thread IS NOT NULL),
  CHECK((state='sending')=(started IS NOT NULL)),
  CHECK((state IN ('lost','stored'))=(picture IS NULL)),
  CHECK((state='stored')=(remote_file IS NOT NULL)),
  CHECK((state='stored')=(remote_id IS NOT NULL)),
  CHECK((state='stored')=(secret IS NOT NULL)),
  CHECK(state='ready' OR (channel IS NOT NULL AND photo IS NOT NULL)),
  CHECK(photo IS NOT NULL OR channel IS NULL)
);
CREATE INDEX talk_media_draft ON talk_media(owner,added) WHERE photo IS NULL;
CREATE INDEX talk_media_pending ON talk_media(channel,state,added) WHERE channel IS NOT NULL;
-- For manual removal of an expired encrypted document. No decryption key or file_id.
CREATE TABLE talk_media_cleanup (
  channel INTEGER NOT NULL, remote_id INTEGER NOT NULL, expired INTEGER NOT NULL,
  PRIMARY KEY(channel,remote_id)
);
CREATE TRIGGER talk_media_expired AFTER UPDATE OF removed ON talk_photos
WHEN OLD.removed IS NULL AND NEW.removed IS NOT NULL
BEGIN
  INSERT OR IGNORE INTO talk_media_cleanup(channel,remote_id,expired)
    SELECT channel,remote_id,NEW.removed FROM talk_media WHERE photo=NEW.id AND state='stored';
  DELETE FROM talk_media WHERE photo=NEW.id;
END;
