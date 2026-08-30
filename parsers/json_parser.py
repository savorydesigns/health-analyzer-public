"""JSON fallback parser (Apple Health exports and similar).

Maps a flat or nested JSON document, best-effort, onto the standardized record
schema. Real-world JSON health exports vary wildly, so this looks for the most
common key names and falls back gracefully. Anything it can't recognize is
ignored rather than raised.
"""

import json

# Candidate top-level keys for each section, in priority order.
_SECTION_KEYS = {
    "labs": ["labs", "lab_results", "labResults", "results", "blood_work"],
    "problems": ["problems", "conditions", "diagnoses", "problem_list"],
    "medications": ["medications", "meds", "drugs", "prescriptions"],
    "allergies": ["allergies", "allergy_list"],
    "vitals": ["vitals", "vital_signs", "vitalSigns", "measurements"],
    "procedures": ["procedures", "surgeries"],
    "immunizations": ["immunizations", "vaccines", "vaccinations"],
}


def parse(path):
    """Parse a JSON medical record at ``path`` into the standardized record dict."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    # Some exports wrap everything under a top-level key (e.g. "record", "data").
    if isinstance(data, dict):
        for wrapper in ("record", "data", "health", "healthData"):
            if wrapper in data and isinstance(data[wrapper], dict):
                data = data[wrapper]
                break

    record = {
        "age_bucket": _extract_age_bucket(data),
        "labs": _map_labs(_get_section(data, "labs")),
        "problems": _map_problems(_get_section(data, "problems")),
        "medications": _map_medications(_get_section(data, "medications")),
        "allergies": _map_allergies(_get_section(data, "allergies")),
        "vitals": _map_vitals(_get_section(data, "vitals")),
        "procedures": _map_procedures(_get_section(data, "procedures")),
        "immunizations": _map_immunizations(_get_section(data, "immunizations")),
    }
    return record


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _get_section(data, section):
    """Return the list for a section by trying its candidate key names."""
    if not isinstance(data, dict):
        return []
    for key in _SECTION_KEYS[section]:
        if key in data and isinstance(data[key], list):
            return data[key]
    return []


def _pick(item, *keys, default=None):
    """First present, non-empty value among ``keys`` in a dict item."""
    if not isinstance(item, dict):
        return default
    for key in keys:
        if key in item and item[key] not in (None, ""):
            return item[key]
    return default


def _extract_age_bucket(data):
    """Derive an age bucket from a top-level age or birth-year field, if present."""
    if not isinstance(data, dict):
        return None
    age = _pick(data, "age")
    if isinstance(age, (int, float)) and age >= 0:
        if age < 10:
            return "under 10"
        return f"{(int(age) // 10) * 10}s"
    return None


def _str(value):
    """Coerce a scalar to a stripped string, or None."""
    if value in (None, ""):
        return None
    return str(value).strip() or None


def _map_labs(items):
    labs = []
    for it in items:
        labs.append(
            {
                "test": _str(_pick(it, "test", "name", "label")),
                "value": _str(_pick(it, "value", "result")),
                "unit": _str(_pick(it, "unit", "units")),
                "reference_range": _str(
                    _pick(it, "reference_range", "referenceRange", "range")
                ),
                "flag": _str(_pick(it, "flag", "interpretation")),
                "date": _str(_pick(it, "date", "date_drawn", "effectiveDate")),
            }
        )
    return labs


def _map_problems(items):
    out = []
    for it in items:
        name = _str(_pick(it, "problem", "name", "condition", "diagnosis")) if isinstance(it, dict) else _str(it)
        if not name:
            continue
        out.append(
            {
                "problem": name,
                "onset_date": _str(_pick(it, "onset_date", "onset", "date")) if isinstance(it, dict) else None,
                "status": _str(_pick(it, "status")) if isinstance(it, dict) else None,
            }
        )
    return out


def _map_medications(items):
    out = []
    for it in items:
        name = _str(_pick(it, "name", "medication", "drug")) if isinstance(it, dict) else _str(it)
        if not name:
            continue
        out.append(
            {
                "name": name,
                "dose": _str(_pick(it, "dose", "dosage")) if isinstance(it, dict) else None,
                "frequency": _str(_pick(it, "frequency", "freq")) if isinstance(it, dict) else None,
                "start_date": _str(_pick(it, "start_date", "start")) if isinstance(it, dict) else None,
            }
        )
    return out


def _map_allergies(items):
    out = []
    for it in items:
        substance = _str(_pick(it, "substance", "allergen", "name")) if isinstance(it, dict) else _str(it)
        if not substance:
            continue
        out.append(
            {
                "substance": substance,
                "reaction": _str(_pick(it, "reaction")) if isinstance(it, dict) else None,
            }
        )
    return out


def _map_vitals(items):
    out = []
    for it in items:
        out.append(
            {
                "measure": _str(_pick(it, "measure", "name", "type")),
                "value": _str(_pick(it, "value", "reading")),
                "unit": _str(_pick(it, "unit", "units")),
                "date": _str(_pick(it, "date", "effectiveDate")),
            }
        )
    return out


def _map_procedures(items):
    out = []
    for it in items:
        name = _str(_pick(it, "procedure", "name")) if isinstance(it, dict) else _str(it)
        if not name:
            continue
        out.append(
            {
                "procedure": name,
                "date": _str(_pick(it, "date")) if isinstance(it, dict) else None,
            }
        )
    return out


def _map_immunizations(items):
    out = []
    for it in items:
        name = _str(_pick(it, "vaccine", "name", "immunization")) if isinstance(it, dict) else _str(it)
        if not name:
            continue
        out.append(
            {
                "vaccine": name,
                "date": _str(_pick(it, "date")) if isinstance(it, dict) else None,
            }
        )
    return out
