"""Сроки локальных снимков сдачи. Удаление сообщений Telegram здесь не выполняется."""

import calendar
from datetime import datetime
from itertools import islice

from .work_common import MOSCOW

DAY = 86400
BATCH = 64


def deadline(start, months):
    """Тот же московский час. Если дня нет, берём последний день месяца."""
    at = datetime.fromtimestamp(start, MOSCOW)
    year, m = divmod(at.month - 1 + months, 12)
    last = calendar.monthrange(at.year + year, m + 1)[1]
    return int(at.replace(year=at.year + year, month=m + 1, day=min(last, at.day)).timestamp())


def months(c):
    return c.one("SELECT months FROM work_retention WHERE id=1")[0]


# При самостоятельной сдаче кадры сотрудника относятся к сдаче автора.
# Новая сдача той же брони не сдвигает дату уже принятой части.
_START = """CASE WHEN e.event IN ('receive','studio')
    THEN coalesce(json_extract(e.detail,'$.submittedAt'),e.at) ELSE e.at END"""
_RETURN = "e.event IN ('submit','receive','studio','part','exchange')"

# При обмене в одном событии бывают и возврат старой вещи, и замечание к
# выдаваемой. Снимок для новой выдачи не должен истечь вместе с возвратом.
_ISSUED = """FROM json_each(e.detail,'$.added') a JOIN holdings h ON h.id=a.value
    JOIN json_each(h.data,'$.photos') f"""
_OUTGOING = f"e.event='exchange' AND EXISTS (SELECT 1 {_ISSUED} WHERE f.value=p.id)"

# Не снимаем обязательное доказательство до проверки сотрудником. При
# частичном приёме событие подтверждает ровно свою партию самостоятельной сдачи.
_PARTIAL = """b.kind='equipment' AND (
      e.event IN ('part','exchange') OR
      (e.event='receive' AND json_array_length(e.detail,'$.remaining')>0) OR
      (e.event='submit' AND EXISTS (
        SELECT 1 FROM work_events r, json_each(r.detail,'$.submittedPhotos') f
        WHERE r.booking_id=e.booking_id AND r.version>e.version AND r.event='receive'
          AND json_array_length(r.detail,'$.remaining')>0 AND f.value=p.id {limit}
      ))
    )"""
_ACCEPTED = f"""b.closed_at IS NOT NULL OR (
    b.status IN ('issued','returned','problem') AND ({_PARTIAL.format(limit="")})
)"""
_ACCEPTED_THEN = f"""b.closed_at<=p.removed OR (
    (b.closed_at IS NOT NULL OR b.status IN ('issued','returned','problem'))
    AND ({_PARTIAL.format(limit="AND r.at<=p.removed")})
)"""

# Расхождение номеров может связать два дела в разных заявках, в том числе
# когда одно из них уже закрыто или второе открыли заново.
_CASES = """FROM work_cases own JOIN work_cases pending ON pending.id IN (own.id,own.related)
    WHERE own.booking_id=b.id"""
_PENDING = f"{_CASES} AND pending.resolved IS NULL"
_UNPROTECTED = f"b.status!='problem' AND NOT EXISTS (SELECT 1 {_PENDING})"

# Если дело переоткрыли, между решениями был промежуток, когда удаление
# разрешалось. При точности до секунды закрытие и очистка могут совпасть.
_PENDING_THEN = f"""{_CASES}
    AND max(own.reported,pending.reported)<p.removed
    AND (pending.resolved IS NULL OR pending.resolved>p.removed)
    AND NOT EXISTS (
      SELECT 1 FROM work_decisions d WHERE d.case_id=pending.id AND d.at<=p.removed
        AND d.verdict IN ('clear','minor','repair','lost','handover')
        AND NOT EXISTS (
          SELECT 1 FROM work_decisions newer WHERE newer.case_id=d.case_id
            AND newer.id>d.id AND newer.verdict='reopen' AND newer.at<p.removed
        )
    )"""

# При уточнении номера держатель меняется без физического возврата.
# Защищаем фото, не предоставляя новому держателю доступ к чужой заявке.
_HELD_ELSEWHERE = f"""EXISTS (
    SELECT 1 {_ISSUED} JOIN bookings b ON b.id=h.booking_id
    WHERE f.value=p.id AND h.booking_id<>e.booking_id
      AND (h.received IS NULL OR b.closed_at IS NULL OR EXISTS (SELECT 1 {_PENDING}))
)"""


def _due(c, booking=None):
    duration = months(c)
    # Грубая нижняя граница по индексу. Конец месяца и високосный год
    # проверяем точно, без округления до полуночи или фиксированных 365 дней.
    scope = " AND e.booking_id=?" if booking is not None else ""
    params = (booking,) if booking is not None else ()
    rows = c.sql(
        f"""SELECT p.id,e.booking_id,e.version,{_START}
            FROM work_events e JOIN bookings b ON b.id=e.booking_id
            JOIN work_photos p ON p.booking_id=e.booking_id AND p.attached=e.version
            WHERE {_RETURN} AND {_START}<=? {scope} AND p.purpose=e.event
              AND ({_ACCEPTED}) AND NOT ({_OUTGOING}) AND {_UNPROTECTED}""",
        c.now - duration * 28 * DAY,
        *params,
    )
    for photo, number, version, start in rows:
        if deadline(start, duration) <= c.now:
            yield photo, number, version, start, duration, c.now


def visible(c, booking):
    """Снимки для журнала, проблем и прямых ссылок, даже между проходами очистки."""
    ids = {
        row[0]
        for row in c.all(
            "SELECT id FROM work_photos WHERE booking_id=? AND attached IS NOT NULL", booking
        )
    }
    if ids:
        ids.difference_update(row[0] for row in _due(c, booking))
    return ids


def expired(c, booking, photo):
    """Запоздавшая публикация проверяет срок, даже если локальная очистка ещё не прошла."""
    return bool(
        c.one(
            """SELECT 1 FROM work_expired_photos WHERE booking_id=?1 AND photo=?2
               UNION ALL SELECT 1 FROM work_legacy_gaps WHERE booking_id=?1 AND photo=?2""",
            booking,
            photo,
        )
    ) or any(row[0] == photo for row in _due(c, booking))


def expire(c):
    """Локальное удаление и основание записываются одной транзакцией."""
    due = list(islice(_due(c), BATCH))
    if due:
        c.db.executemany(
            """INSERT INTO work_expired_photos(photo,booking_id,version,started,months,removed)
               VALUES(?,?,?,?,?,?)""",
            due,
        )
        c.db.executemany("DELETE FROM work_photos WHERE id=?", ((row[0],) for row in due))
    # У черновиков и фотографий выдачи остаются свои прежние сроки.
    old = c.sql(
        f"""DELETE FROM work_photos WHERE id IN (
          SELECT p.id FROM work_photos p JOIN bookings b ON b.id=p.booking_id
          JOIN work_events e ON e.booking_id=p.booking_id AND e.version=p.attached
          WHERE p.added<=? AND b.closed_at IS NOT NULL
            AND (p.purpose IN ('issue','extra') OR ({_OUTGOING})) AND {_UNPROTECTED}
            AND NOT ({_HELD_ELSEWHERE})
          LIMIT ?)""",
        c.now - 365 * DAY,
        BATCH,
    ).rowcount
    drafts = c.sql(
        "DELETE FROM work_photos WHERE attached IS NULL AND added<=?", c.now - 7 * DAY
    ).rowcount
    if due or old or drafts:
        c.changed()


def validate_expirations(db, now):
    """Проверка резервной копии. Увеличение срока не возвращает исчезнувшие кадры."""
    if not db.execute("SELECT 1 FROM work_retention WHERE id=1").fetchone():
        raise ValueError("Отсутствуют настройки work_retention.")
    # Старые пропуски остаются под прежней проверкой срока в tools/recovery.
    # После 031 каждый новый пропуск обязан иметь собственную запись очистки,
    # даже через несколько лет и при последующей смене срока.
    if db.execute(
        f"""WITH expected AS (
              SELECT e.booking_id,e.version,f.value AS id,f.type
              FROM work_events e, json_each(e.detail,'$.photos') f WHERE {_RETURN}
            )
            SELECT 1 FROM expected p JOIN work_events e USING(booking_id,version)
            LEFT JOIN work_photos w ON w.id=p.id AND w.booking_id=p.booking_id
              AND w.attached=p.version AND w.purpose=e.event
            LEFT JOIN work_expired_photos x ON x.photo=p.id AND x.booking_id=p.booking_id
              AND x.version=p.version
            LEFT JOIN work_legacy_gaps g ON g.photo=p.id AND g.booking_id=p.booking_id
              AND g.version=p.version
            WHERE p.type!='integer' OR (w.id IS NULL AND x.photo IS NULL AND g.photo IS NULL
              AND NOT ({_OUTGOING}))
            UNION ALL
            SELECT 1 FROM work_legacy_gaps g JOIN work_events e USING(booking_id,version)
            WHERE NOT ({_RETURN} OR e.event IN ('issue','extra'))
              OR EXISTS (SELECT 1 FROM work_photos WHERE id=g.photo)
              OR EXISTS (SELECT 1 FROM work_expired_photos WHERE photo=g.photo)
              OR 1<>(SELECT count(*) FROM json_each(e.detail,'$.photos') f
                     WHERE f.type='integer' AND f.value=g.photo)
            UNION ALL
            SELECT 1 FROM work_events e JOIN json_each(e.detail,'$.added') a
            JOIN holdings h ON h.id=a.value JOIN bookings target ON target.id=h.booking_id
            JOIN json_each(h.data,'$.photos') f
            WHERE e.event IN ('issue','extra','exchange') AND h.booking_id<>e.booking_id
              AND (h.received IS NULL OR target.closed_at IS NULL)
              AND NOT EXISTS (
                SELECT 1 FROM work_photos w WHERE w.id=f.value AND w.booking_id=e.booking_id
                  AND w.attached=e.version AND w.purpose=e.event AND w.owner=h.issuer
                UNION ALL
                SELECT 1 FROM work_legacy_gaps g WHERE g.photo=f.value
                  AND g.booking_id=e.booking_id AND g.version=e.version
              )
            LIMIT 1"""
    ).fetchone():
        raise ValueError("Фото сдачи не соответствует событию или отсутствует без записи очистки.")
    rows = db.execute(
        f"""SELECT p.started,p.months,p.removed,{_START},e.at,
              ({_RETURN}) AND ({_ACCEPTED_THEN}) AND NOT ({_OUTGOING})
              AND NOT EXISTS (SELECT 1 FROM work_photos w WHERE w.id=p.id)
              AND 1=(SELECT count(*) FROM json_each(e.detail,'$.photos') f
                     WHERE f.type='integer' AND f.value=p.id)
              AND NOT EXISTS (SELECT 1 {_PENDING_THEN})
           FROM (SELECT photo AS id,* FROM work_expired_photos) p
           LEFT JOIN work_events e ON e.booking_id=p.booking_id AND e.version=p.version
           LEFT JOIN bookings b ON b.id=p.booking_id"""
    )
    for started, duration, removed, expected, attached, valid in rows:
        if not (
            valid
            and started == expected
            and started <= attached <= removed <= now
            and deadline(started, duration) <= removed
        ):
            raise ValueError("Фото сдачи не соответствует журналу истечения срока.")
