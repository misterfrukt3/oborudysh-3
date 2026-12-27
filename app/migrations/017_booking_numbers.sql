-- The primary key always addresses the same booking, including after a change of room.
-- Human-readable numbers are distinct within each resource. Keep a number permanently
-- reserved if a person moves to the other room and later returns to this one.
ALTER TABLE bookings ADD COLUMN ref_no INTEGER CHECK(ref_no IS NULL OR (typeof(ref_no)='integer' AND ref_no>0));
CREATE TABLE booking_numbers (
 booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
 kind TEXT NOT NULL CHECK(kind IN ('equipment','626','628')),
 ref_no INTEGER NOT NULL CHECK(typeof(ref_no)='integer' AND ref_no>0),
 PRIMARY KEY(booking_id,kind), UNIQUE(kind,ref_no)
);
INSERT INTO booking_numbers SELECT id,kind,id FROM bookings;
UPDATE bookings SET ref_no=id;
CREATE INDEX booking_number_search ON bookings(ref_no,kind);
CREATE TRIGGER booking_ref_validate BEFORE UPDATE OF ref_no ON bookings
WHEN NOT EXISTS (SELECT 1 FROM booking_numbers n
                  WHERE n.booking_id=NEW.id AND n.kind=NEW.kind AND n.ref_no=NEW.ref_no)
BEGIN
 SELECT RAISE(ABORT,'Unknown booking reference');
END;
CREATE TRIGGER booking_ref_allocate AFTER INSERT ON bookings
BEGIN
 INSERT INTO booking_numbers(booking_id, kind, ref_no)
 SELECT NEW.id,NEW.kind,coalesce(NEW.ref_no,max(ref_no)+1,1) FROM booking_numbers WHERE kind=NEW.kind;
 UPDATE bookings SET ref_no=(SELECT ref_no FROM booking_numbers WHERE booking_id=NEW.id AND kind=NEW.kind)
 WHERE id=NEW.id;
END;
CREATE TRIGGER booking_ref_move AFTER UPDATE OF kind ON bookings WHEN OLD.kind<>NEW.kind
BEGIN
 INSERT INTO booking_numbers(booking_id, kind, ref_no)
 SELECT NEW.id,NEW.kind,coalesce(max(ref_no),0)+1 FROM booking_numbers WHERE kind=NEW.kind
 ON CONFLICT(booking_id,kind) DO NOTHING;
 UPDATE bookings SET ref_no=(SELECT ref_no FROM booking_numbers WHERE booking_id=NEW.id AND kind=NEW.kind)
 WHERE id=NEW.id;
END;
