"""Display names for Media BMSTU departments, independent of permissions."""


def renamed_units(values):
    if not isinstance(values, list) or "Дизайн" not in values:
        return values
    result = []
    for name in values:
        value = "Прод" if name == "Дизайн" else name
        if value == "Прод" and value in result:
            continue
        result.append(value)
    return result


def reserved_unit(value):
    return isinstance(value, str) and value.lower().replace(" ", "") == "mediatech"


def current_units(data, *, submitted=False):
    """Project a historical form onto the current department names without mutating its history."""
    if not isinstance(data, dict) or "unit" not in data:
        return data
    names = renamed_units(data["unit"])
    # Old snapshots can be displayed or corrected. New input must be rejected
    # explicitly by validate_draft instead of silently dropping a choice.
    if not submitted and isinstance(names, list):
        names = [name for name in names if not reserved_unit(name)]
    return {**data, "unit": names}
