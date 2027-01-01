"""02.03. Staff edit prose; the booking state machine selects the next step and its facts."""

from .common import clean, field_errors, units

# Named substitutions are plain words, never expressions, HTML or format strings.
TEMPLATES = {
    "pending": (
        "Ожидает согласования",
        "Ждём решения {кто}. Точный срок ответа не установлен.",
    ),
    "correction": (
        "На доработке",
        "Исправь заявку до {срок}. Затем резерв освободится.",
    ),
    "offerAuthor": (
        "Просьба о переносе · автор",
        "Выбери другое время или договорись в чате оставить исходное. Резерв сохранён.",
    ),
    "offerStaff": (
        "Просьба о переносе · сотрудник",
        "Обсуди время с автором в чате. Исходный резерв сохранён.",
    ),
    "reconfirm": (
        "После переноса",
        "Ждём подтверждения нового времени от назначенных сотрудников.",
    ),
    "awaitIssuer": (
        "Нужен сотрудник на выдачу",
        "Заявка согласована. Ждём назначения на выдачу техники.",
    ),
    "awaitOpener": (
        "Нужен сотрудник на открытие",
        "Заявка согласована. Ждём назначения на открытие студии.",
    ),
    "collect": ("Техника · выдача", "Забери комплект {время}."),
    "enter": ("Студия · начало", "Приходи в студию {время}."),
    "studioAuthor": (
        "Студия закрыта · автор",
        "Выбери другое время или напиши в чат брони.",
    ),
    "studioStaff": (
        "Студия закрыта · сотрудник",
        "Обсуди с автором другое время или студию.",
    ),
    "studioStarted": (
        "Студия закрыта · время начала прошло",
        "Уточни дальнейшие действия в чате брони.",
    ),
    "studioPhotos": ("Студия · сдача", "Передай фотографии помещения на проверку."),
    "awaitReceiver": (
        "Нужен сотрудник на приём",
        "Уточни возврат в чате заявки. Ждём назначения на приём.",
    ),
    "return": ("Техника · возврат", "Согласуй возврат с принимающим сотрудником."),
    "returned": ("Ожидает приёма", "Сдача зафиксирована. Дождись проверки сотрудника."),
    "problem": ("Проверка расхождений", "Команда проверяет расхождения. Свяжись с нами в чате."),
    "closed": ("Приём подтверждён", "Возврат подтверждён."),
    "released": ("Резерв снят без указания причины", "Резерв освобождён."),
}


def templates():
    return [{"key": k, "title": title, "text": text} for k, (title, text) in TEMPLATES.items()]


def validate_hints(mapping):
    if not isinstance(mapping, dict) or mapping.keys() - TEMPLATES.keys():
        field_errors({"bookingHints": "Выбери подсказку из списка."})
    for key, text in mapping.items():
        title, default = TEMPLATES[key]
        if not clean(text) or units(text) > 400:
            field_errors({"bookingHints": f"«{title}». Введи от 1 до 400 символов."})
        rest = text
        for marker in ("{кто}", "{срок}", "{время}"):
            if marker in default:
                if text.count(marker) != 1:
                    field_errors({"bookingHints": f"«{title}». Оставь в тексте одну метку {marker}."})
                rest = rest.replace(marker, "")
        if "{" in rest or "}" in rest:
            field_errors({"bookingHints": f"«{title}». Убери неизвестную метку или фигурные скобки."})


def hint(c, key, **values):
    message = c.cfg.get("bookingHints", {}).get(key, TEMPLATES[key][1])
    for name, value in values.items():
        message = message.replace("{" + name + "}", value)
    return message
