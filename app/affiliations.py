"""Names used by profiles, forms and the organisation directory."""

# Keep the stable codes used by saved filters and historical profiles.
DEPARTMENT_CODES = {"Фото": "Фотоотдел", "Видео": "Видеоотдел"}


def reserved_unit(value):
    return isinstance(value, str) and "".join(value.casefold().split()) == "mediatech"


def current_units(data, *, submitted=False):
    """Treat design and production as distinct, including in historical drafts."""
    if not isinstance(data, dict) or not isinstance(data.get("unit"), list):
        return data
    names = [
        DEPARTMENT_CODES.get(name, name) if isinstance(name, str) else name
        for name in data["unit"]
        if submitted or not reserved_unit(name)
    ]
    return {**data, "unit": names}
