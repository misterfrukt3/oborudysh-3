-- A room keeps its version after removal. Old links must never name the next picture.
CREATE TABLE studio_photos (
    room TEXT NOT NULL PRIMARY KEY CHECK(room IN ('626','628')),
    version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version > 0),
    picture BLOB,
    fingerprint TEXT,
    CHECK((picture IS NULL AND fingerprint IS NULL) OR
          (typeof(picture)='blob' AND length(picture) BETWEEN 1 AND 1425000 AND
           typeof(fingerprint)='text' AND length(fingerprint)=64))
);
