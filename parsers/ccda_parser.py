"""HL7 CCDA / CCD R2.1 parser (athenaHealth, Epic MyChart, Cerner exports).

Parses the structured body of a CCDA document with ``lxml`` and returns the
standardized record schema. PII is removed *structurally* at parse time
(Layer 1 of the scrubbing pipeline): patient name, full date of birth, MRN/SSN
ids, address, telecom, and provider/organization names are never copied into
the output. Birth date is converted to a coarse age bucket ("40s") only.
"""

from datetime import datetime, date

from lxml import etree

# CCDA namespaces.
NS = {
    "hl7": "urn:hl7-org:v3",
    "sdtc": "urn:hl7-org:sdtc",
}

# LOINC codes identifying each section in <section><code code="..."/>.
SECTION_CODES = {
    "results": "30954-2",
    "problems": "11450-4",
    "medications": "10160-0",
    "allergies": "48765-2",
    "vitals": "8716-3",
    "procedures": "47519-4",
    "immunizations": "11369-6",
}

# Provider / organization replacements (Layer 1).
PROVIDER_PLACEHOLDER = "Your Provider"
CLINIC_PLACEHOLDER = "Your Clinic"


def parse(path):
    """Parse a CCDA XML file at ``path`` into the standardized record dict."""
    # recover=True tolerates the minor encoding/entity quirks common in EHR exports.
    parser = etree.XMLParser(recover=True, huge_tree=True)
    tree = etree.parse(str(path), parser)
    root = tree.getroot()

    record = {
        "age_bucket": _extract_age_bucket(root),
        "labs": _parse_results(root),
        "problems": _parse_problems(root),
        "medications": _parse_medications(root),
        "allergies": _parse_allergies(root),
        "vitals": _parse_vitals(root),
        "procedures": _parse_procedures(root),
        "immunizations": _parse_immunizations(root),
    }
    return record


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _x(node, xpath):
    """Namespaced xpath helper returning a list."""
    return node.xpath(xpath, namespaces=NS)


def _first(node, xpath):
    """First match of an xpath, or None."""
    res = _x(node, xpath)
    return res[0] if res else None


def _text(node, xpath):
    """Stripped text of the first matching node/attribute, or None."""
    res = _first(node, xpath)
    if res is None:
        return None
    if isinstance(res, str):  # attribute result
        val = res.strip()
        return val or None
    val = (res.text or "").strip()
    return val or None


def _find_section(root, loinc_code):
    """Return the <section> element whose <code> matches the LOINC code."""
    sections = _x(
        root,
        ".//hl7:component/hl7:structuredBody/hl7:component/hl7:section",
    )
    for section in sections:
        code = _text(section, "./hl7:code/@code")
        if code == loinc_code:
            return section
    return None


def _format_date(value):
    """Convert an HL7 timestamp (YYYYMMDD...) to YYYY-MM-DD; passthrough otherwise."""
    if not value:
        return None
    digits = value.strip()
    if len(digits) >= 8 and digits[:8].isdigit():
        y, m, d = digits[0:4], digits[4:6], digits[6:8]
        return f"{y}-{m}-{d}"
    if len(digits) >= 4 and digits[:4].isdigit():
        return digits[:4]
    return digits or None


def _extract_age_bucket(root):
    """Convert patient <birthTime> to a decade bucket ("40s"). Never stores DOB."""
    birth = _text(
        root,
        ".//hl7:recordTarget/hl7:patientRole/hl7:patient/hl7:birthTime/@value",
    )
    if not birth or len(birth) < 4 or not birth[:4].isdigit():
        return None
    birth_year = int(birth[:4])
    birth_month = int(birth[4:6]) if len(birth) >= 6 and birth[4:6].isdigit() else 1
    birth_day = int(birth[6:8]) if len(birth) >= 8 and birth[6:8].isdigit() else 1
    try:
        dob = date(birth_year, birth_month, birth_day)
    except ValueError:
        dob = date(birth_year, 1, 1)
    today = date.today()
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    if age < 0:
        return None
    if age < 10:
        return "under 10"
    decade = (age // 10) * 10
    return f"{decade}s"


# --------------------------------------------------------------------------- #
# Section parsers
# --------------------------------------------------------------------------- #

def _parse_results(root):
    """Lab / blood-work results: name, value, unit, reference range, flag, date."""
    section = _find_section(root, SECTION_CODES["results"])
    if section is None:
        return []
    labs = []
    # Each panel is an organizer; each result is an observation within it.
    observations = _x(section, ".//hl7:observation")
    for obs in observations:
        name = _text(obs, "./hl7:code/@displayName") or _text(
            obs, "./hl7:text"
        )
        value = _text(obs, "./hl7:value/@value")
        # Some values are coded rather than physical quantities.
        if value is None:
            value = _text(obs, "./hl7:value/@displayName") or _text(obs, "./hl7:value")
        unit = _text(obs, "./hl7:value/@unit")
        flag = _text(obs, "./hl7:interpretationCode/@code")
        low = _text(obs, "./hl7:referenceRange//hl7:low/@value")
        high = _text(obs, "./hl7:referenceRange//hl7:high/@value")
        ref_text = _text(obs, "./hl7:referenceRange//hl7:text")
        if low or high:
            reference_range = f"{low or ''}-{high or ''}".strip("-") or None
        else:
            reference_range = ref_text
        drawn = _format_date(
            _text(obs, "./hl7:effectiveTime/@value")
            or _text(obs, "./hl7:effectiveTime/hl7:low/@value")
        )
        if not name and value is None:
            continue
        labs.append(
            {
                "test": name,
                "value": value,
                "unit": unit,
                "reference_range": reference_range,
                "flag": flag,
                "date": drawn,
            }
        )
    return labs


def _parse_problems(root):
    """Active problem / diagnosis list with onset dates."""
    section = _find_section(root, SECTION_CODES["problems"])
    if section is None:
        return []
    problems = []
    for obs in _x(section, ".//hl7:observation"):
        # Problem observations carry the diagnosis in <value>.
        name = _text(obs, "./hl7:value/@displayName") or _text(
            obs, "./hl7:code/@displayName"
        )
        if not name:
            continue
        onset = _format_date(
            _text(obs, "./hl7:effectiveTime/hl7:low/@value")
            or _text(obs, "./hl7:effectiveTime/@value")
        )
        status = _text(obs, "./hl7:statusCode/@code")
        entry = {"problem": name, "onset_date": onset, "status": status}
        if entry not in problems:
            problems.append(entry)
    return problems


def _parse_medications(root):
    """Medications: name, dose, frequency, start date."""
    section = _find_section(root, SECTION_CODES["medications"])
    if section is None:
        return []
    meds = []
    for sa in _x(section, ".//hl7:substanceAdministration"):
        name = _text(
            sa,
            ".//hl7:manufacturedMaterial/hl7:code/@displayName",
        ) or _text(sa, ".//hl7:manufacturedMaterial/hl7:name")
        if not name:
            name = _text(sa, "./hl7:text")
        if not name:
            continue
        dose_value = _text(sa, "./hl7:doseQuantity/@value")
        dose_unit = _text(sa, "./hl7:doseQuantity/@unit")
        dose = None
        if dose_value:
            dose = f"{dose_value} {dose_unit}".strip() if dose_unit else dose_value
        # Frequency lives in effectiveTime with xsi:type PIVL_TS (period).
        period_value = _text(sa, ".//hl7:period/@value")
        period_unit = _text(sa, ".//hl7:period/@unit")
        frequency = None
        if period_value:
            frequency = (
                f"every {period_value} {period_unit}".strip()
                if period_unit
                else f"every {period_value}"
            )
        start = _format_date(_text(sa, ".//hl7:effectiveTime/hl7:low/@value"))
        meds.append(
            {
                "name": name,
                "dose": dose,
                "frequency": frequency,
                "start_date": start,
            }
        )
    return meds


def _parse_allergies(root):
    """Allergies: substance and reaction."""
    section = _find_section(root, SECTION_CODES["allergies"])
    if section is None:
        return []
    allergies = []
    for act in _x(section, ".//hl7:entry/hl7:act"):
        for obs in _x(act, ".//hl7:observation"):
            substance = _text(
                obs,
                ".//hl7:participant//hl7:playingEntity/hl7:code/@displayName",
            ) or _text(obs, ".//hl7:participant//hl7:playingEntity/hl7:name")
            if not substance:
                continue
            # Reaction is a nested observation referenced by entryRelationship.
            reaction = _text(
                obs,
                ".//hl7:entryRelationship/hl7:observation/hl7:value/@displayName",
            )
            entry = {"substance": substance, "reaction": reaction}
            if entry not in allergies:
                allergies.append(entry)
    return allergies


# Common LOINC codes for vital signs, mapped to friendly labels.
VITAL_LABELS = {
    "29463-7": "Weight",
    "3141-9": "Weight",
    "8302-2": "Height",
    "8306-3": "Height",
    "39156-5": "BMI",
    "8480-6": "Systolic BP",
    "8462-4": "Diastolic BP",
    "8867-4": "Heart rate",
    "8310-5": "Body temperature",
    "2708-6": "Oxygen saturation",
    "9279-1": "Respiratory rate",
}


def _parse_vitals(root):
    """Vitals: weight, height, BMI, blood pressure, heart rate with dates."""
    section = _find_section(root, SECTION_CODES["vitals"])
    if section is None:
        return []
    vitals = []
    for obs in _x(section, ".//hl7:observation"):
        code = _text(obs, "./hl7:code/@code")
        label = VITAL_LABELS.get(code) or _text(obs, "./hl7:code/@displayName")
        value = _text(obs, "./hl7:value/@value")
        if value is None:
            continue
        unit = _text(obs, "./hl7:value/@unit")
        when = _format_date(
            _text(obs, "./hl7:effectiveTime/@value")
            or _text(obs, "./hl7:effectiveTime/hl7:low/@value")
        )
        vitals.append(
            {
                "measure": label,
                "value": value,
                "unit": unit,
                "date": when,
            }
        )
    return vitals


def _parse_procedures(root):
    """Notable procedures with dates."""
    section = _find_section(root, SECTION_CODES["procedures"])
    if section is None:
        return []
    procedures = []
    # Procedures appear as <procedure>, <act>, or <observation> entries.
    for node in _x(
        section, ".//hl7:entry/hl7:procedure | .//hl7:entry/hl7:act | .//hl7:entry/hl7:observation"
    ):
        name = _text(node, "./hl7:code/@displayName") or _text(node, "./hl7:text")
        if not name:
            continue
        when = _format_date(
            _text(node, "./hl7:effectiveTime/@value")
            or _text(node, "./hl7:effectiveTime/hl7:low/@value")
        )
        entry = {"procedure": name, "date": when}
        if entry not in procedures:
            procedures.append(entry)
    return procedures


def _parse_immunizations(root):
    """Vaccine name and date."""
    section = _find_section(root, SECTION_CODES["immunizations"])
    if section is None:
        return []
    immunizations = []
    for sa in _x(section, ".//hl7:substanceAdministration"):
        name = _text(
            sa, ".//hl7:manufacturedMaterial/hl7:code/@displayName"
        ) or _text(sa, ".//hl7:manufacturedMaterial/hl7:name")
        if not name:
            continue
        when = _format_date(
            _text(sa, "./hl7:effectiveTime/@value")
            or _text(sa, "./hl7:effectiveTime/hl7:low/@value")
        )
        entry = {"vaccine": name, "date": when}
        if entry not in immunizations:
            immunizations.append(entry)
    return immunizations
