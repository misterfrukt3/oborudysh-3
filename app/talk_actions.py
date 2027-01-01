"""Transactional actions on one support question or booking conversation."""

from . import access, talk_media
from .common import (
    Problem,
    bad,
    conflict,
    deny,
    field_errors,
    hidden,
    only,
    packed,
    require_version,
    units,
)
from .talk_core import (
    COMPLAINT,
    active_staff,
    assigned,
    booking,
    category,
    closed_at,
    identifier,
    message_input,
    person,
    public_id,
    staff_access,
    targets,
    thread,
)
from .talk_delivery import attach, expire_media, queue


def event(c, t, label, detail=None):
    # No link between an anonymous user and a thread in the shared user activity log.
    return c.sql(
        "INSERT INTO talk_events(thread,actor,at,event,detail) VALUES(?,?,?,?,?)",
        t["id"],
        None if t["anonymous"] and c.uid == t["owner"] else c.uid,
        c.now,
        label,
        packed(detail or {}),
    ).lastrowid


def message(c, t, b, req, *, initial=False):
    owner = c.uid == t["owner"]
    private = req.get("action") == "note"
    if private and owner:
        deny()
    source = req.get("source", "app")
    if source not in ("app", "bot") or (source == "bot" and not owner):
        bad()
    body, photos = message_input(req, chat=bool(b), anonymous=t["anonymous"], uploads=True)
    if photos:
        talk_media.ensure_enabled(c)
        if c.links and any(type(item) is int for item in photos):
            bad("Выбери фото с устройства. Учебные образцы доступны только на стенде.")
    answer = None
    if req.get("reply") is not None:
        answer = c.one(
            "SELECT * FROM talk_messages WHERE public_id=? AND thread=?",
            identifier(req["reply"]),
            t["id"],
        )
        if not answer or (answer["private"] and not private):
            hidden()
    if closed_at(t, b) and (b or not owner or req.get("action") != "continue"):
        conflict("Эта переписка закрыта.")
    if not closed_at(t, b) and req.get("action") == "continue":
        conflict("Обсуждение уже открыто.")
    if t["closed"]:
        # Reopening must not restore expired photos before the next maintenance pass.
        expire_media(c, t, b)
    name = "Анонимно" if owner and t["anonymous"] else person(c, c.uid)["name"]
    role = (
        "Автор"
        if owner
        else (
            "Старший администратор"
            if c.me["staff"] == "senior"
            else "Куратор"
            if b and c.uid == b["curator"]
            else "Администратор"
        )
    )
    mid = c.sql(
        """INSERT INTO talk_messages(public_id,thread,sender,name,role,at,body,private,reply,source)
                 VALUES(?,?,?,?,?,?,?,?,?,?)""",
        public_id(c, "message"),
        t["id"],
        c.uid,
        name,
        role,
        c.now,
        body,
        private,
        answer["id"] if answer else None,
        source,
    ).lastrowid
    attach(c, mid, photos, t, private=private, initial=initial)
    if not private:
        if owner:
            waiting = t["waiting"] if t["waiting"] is not None else c.now
            state = "working" if t["attention"] == "working" and not t["closed"] else "waiting"
            c.sql(
                """UPDATE talk_threads SET closed=NULL,closed_by=NULL,attention=?,waiting=?,
                     version=version+? WHERE id=?""",
                state,
                waiting,
                int(not initial),
                t["id"],
            )
            if t["closed"]:
                event(c, t, "Обсуждение продолжено")
            # A private Telegram draft gets its registration number and reply
            # keyboard from private_questions.submit in the same transaction.
            if initial and not (c.links and source == "bot"):
                queue(c, t, "Вопрос зарегистрирован.", author=True, key=f"accepted:{t['id']}")
            # Link to the authorized view. Staff notifications omit the body and the author's identity.
            queue(c, t, "Новый вопрос" if initial else "Новое сообщение автора", message=mid)
        else:
            # First answer in a free queue claims only the conversation, never a booking task.
            holder = t["assigned"] if assigned(c, t, b) else c.uid
            c.sql(
                """UPDATE talk_threads SET attention='answered',waiting=NULL,assigned=?,
                     version=version+1 WHERE id=?""",
                holder,
                t["id"],
            )
            queue(c, t, body or "Получена фотография", author=True, message=mid)
    c.changed()
    return {"number": t["id"], "version": t["version"] + int(not private and not initial)}


def private_replies(c):
    """Only the account that opened this chat can link its own support thread."""
    return bool(
        not c.demo
        and not c.preview_user
        and c.me
        and c.one(
            """SELECT 1 FROM test_guests g JOIN test_owner b
               WHERE g.telegram_id=? AND (? IS NULL OR b.bot_id=?)""",
            c.me["telegram_id"],
            c.links.bot_id if c.links else None,
            c.links.bot_id if c.links else None,
        )
    )


def ask(c, req):
    access.allow(c, "session")
    only(
        req,
        "topic",
        "text",
        "photos",
        "anonymous",
        "subject",
        "related",
        "source",
        "confirm",
        "replyInBot",
    )
    if req.get("confirm") is not True:
        bad("Подтверди отправку обращения.")
    topic = category(c, req.get("topic"))
    anonymous = req.get("anonymous", False)
    related = req.get("related")
    source = req.get("source", "app")
    link = req.get("replyInBot", False)
    if type(link) is not bool or (link and (source != "app" or not private_replies(c))):
        bad("Открой личный чат с ботом и попробуй снова.")
    if type(anonymous) is not bool or source not in ("app", "bot"):
        bad()
    if anonymous and related is not None:
        bad("Анонимное обращение нельзя связать с бронью.")
    if related is not None and booking(c, identifier(related))["user_id"] != c.uid:
        hidden()
    subject = req.get("subject")
    if topic["key"] == COMPLAINT:
        if type(subject) is not int or subject not in {x["id"] for x in targets(c)}:
            field_errors({"subject": "Выбери обычного администратора."})
    elif subject is not None:
        bad()
    message_input(req, anonymous=anonymous, uploads=True)
    n = public_id(c, "thread")
    c.sql(
        """INSERT INTO talk_threads(id,owner,topic,title,related,anonymous,subject,origin,created,waiting)
             VALUES(?,?,?,?,?,?,?,?,?,?)""",
        n,
        c.uid,
        topic["key"],
        topic["title"],
        related,
        anonymous,
        subject,
        source,
        c.now,
        c.now,
    )
    if source == "app" and (link or (c.links and private_replies(c))):
        c.sql("INSERT INTO telegram_question_links VALUES(?,?)", n, c.me["telegram_id"])
    return message(c, thread(c, n), None, req, initial=True)


def chat(c, n, req):
    b = booking(c, n)
    t = c.one("SELECT * FROM talk_threads WHERE booking_id=?", n)
    if t:
        return apply(c, t, req)
    only(req, "action", "text", "photos", "reply", "version", "source")
    require_version(req, 0)
    if req.get("action") != "send" or closed_at(None, b):
        conflict("Для этой брони сейчас нельзя начать переписку.")
    uid = public_id(c, "thread")
    c.sql(
        """INSERT INTO talk_threads(id,owner,booking_id,topic,title,anonymous,origin,created,version)
             VALUES(?,?,?,?,?,0,'app',?,0)""",
        uid,
        b["user_id"],
        n,
        b["kind"],
        b["title"],
        c.now,
    )
    return message(c, thread(c, uid), b, req)


def mark_read(c, t, req):
    only(req, "action", "ids")
    ids = req.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 30:
        bad()
    mids = []
    for mid in ids:
        x = c.one(
            "SELECT * FROM talk_messages WHERE thread=? AND public_id=?", t["id"], identifier(mid)
        )
        if not x or (x["private"] and t["owner"] == c.uid):
            hidden()
        if x["sender"] != c.uid:
            mids.append(x["id"])
    changed = False
    for mid in mids:
        if c.sql("INSERT OR IGNORE INTO talk_reads VALUES(?,?,?)", c.uid, mid, c.now).rowcount:
            changed = True
    if changed:
        c.changed()
    return {"number": t["id"]}


def transfer(c, t, uid):
    """Both handoff paths use the same policy. The caller advances the thread version."""
    if uid is not None:
        identifier(uid)
        if uid == t["subject"] or not active_staff(c, uid, bool(t["subject"])):
            bad("Сейчас нельзя передать диалог этому сотруднику.")
        if uid == t["owner"] and not t["anonymous"]:
            bad("Автор не может вести свою переписку за команду.")
    # An anonymous handoff is an invitation, never a public test of who the author is.
    # A staff member can then claim the shared question by taking it or answering it.
    target = None if t["anonymous"] else uid
    c.sql(
        """UPDATE talk_threads SET assigned=?,attention=CASE
           WHEN ? IS NULL AND attention='working' THEN 'waiting' ELSE attention END WHERE id=?""",
        target,
        target,
        t["id"],
    )
    eid = event(c, t, "Передача диалога", {"to": uid})
    if uid:
        if t["anonymous"]:
            queue(
                c,
                t,
                "Коллега просит подключиться к анонимному обращению в общей очереди.",
                key=f"invite:{eid}",
                to=uid,
            )
        else:
            queue(c, t, "Тебе передали переписку", key=f"transfer:{eid}", to=uid)


def manage(c, t, b, req):
    action = req.get("action")
    if not staff_access(c, t, c.uid):
        deny()
    if closed_at(t, b):
        conflict("Переписка закрыта.")
    if action in ("work", "skip"):
        only(req, "action", "version")
        if t["waiting"] is None:
            conflict("Нет вопроса, который ждёт ответа.")
        if action == "work":
            c.sql("UPDATE talk_threads SET attention='working',assigned=? WHERE id=?", c.uid, t["id"])
            event(c, t, "В работе")
        else:
            c.sql("UPDATE talk_threads SET attention='none',waiting=NULL WHERE id=?", t["id"])
            event(c, t, "Ответ не требуется")
    elif action == "transfer":
        only(req, "action", "version", "to")
        transfer(c, t, req.get("to"))
    elif action == "category" and not b:
        only(req, "action", "version", "topic")
        topic = category(c, req.get("topic"))
        if topic["key"] == COMPLAINT and t["subject"] is None:
            bad("Жалобу может создать только автор.")
        # subject is immutable. A recategorized complaint is still confidential.
        c.sql(
            "UPDATE talk_threads SET topic=?,title=? WHERE id=?", topic["key"], topic["title"], t["id"]
        )
        event(c, t, "Изменена категория", {"topic": topic["key"]})
    elif action == "close" and not b:
        only(req, "action", "version")
        c.sql(
            """UPDATE talk_threads SET closed=?,closed_by=?,cycle=cycle+1,waiting=NULL,attention='none'
                 WHERE id=?""",
            c.now,
            c.uid,
            t["id"],
        )
        eid = event(c, t, "Закрыто")
        queue(c, t, "Обращение закрыто. Удалось решить вопрос?", author=True, key=f"close:{eid}")
    else:
        bad()
    c.sql("UPDATE talk_threads SET version=version+1 WHERE id=?", t["id"])
    c.changed()
    return {"number": t["id"], "version": t["version"] + 1}


def apply(c, t, req):
    action = req.get("action")
    if action == "read":
        return mark_read(c, t, req)
    require_version(req, t["version"])
    b = booking(c, t["booking_id"]) if t["booking_id"] else None
    if action in ("send", "note", "continue"):
        only(req, "action", "version", "text", "photos", "reply", "source")
        return message(c, t, b, req)
    if action == "rate":
        only(req, "action", "version", "solved", "comment")
        if b or c.uid != t["owner"] or not t["closed"]:
            deny()
        solved = req.get("solved")
        comment = req.get("comment", "")
        if type(solved) is not bool or not isinstance(comment, str) or units(comment) > 400:
            raise Problem(422, "RATING", "Проверь оценку и комментарий.")
        if not c.sql(
            "INSERT OR IGNORE INTO talk_reviews VALUES(?,?,?,?,?)",
            t["id"],
            t["cycle"],
            solved,
            comment.strip(),
            c.now,
        ).rowcount:
            conflict("Ты уже оценил ответ.")
        c.changed()
        return {"number": t["id"]}
    return manage(c, t, b, req)
