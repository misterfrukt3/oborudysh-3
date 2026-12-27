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


def current_units(data):
    """Project a historical form onto the current department names without mutating its history."""
    if not isinstance(data, dict) or "unit" not in data:
        return data
    return {**data, "unit": renamed_units(data["unit"])}
