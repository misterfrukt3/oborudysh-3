-- Moving into or out of a warning window updates the same work card even
-- when nothing about the booking itself changed.
CREATE TABLE report_alerts (
 booking INTEGER PRIMARY KEY REFERENCES bookings(id),
 signal TEXT NOT NULL CHECK(signal IN ('decision','curator','')),
 revision INTEGER NOT NULL CHECK(revision>0), posted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX report_alerts_active ON report_alerts(booking) WHERE signal!='';
