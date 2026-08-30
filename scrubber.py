"""PII scrubbing pipeline (Layers 2 and 3).

Layer 1 (structural removal) happens inside the parsers. This module applies:

* **Layer 2 — regex scrubbing:** SSN, US phone numbers, emails, standalone ZIP
  codes, and ``MRN: 1234567`` patterns are replaced with ``[REDACTED]``.
* **Layer 3 — spaCy NER:** any string longer than 20 characters (narrative /
  notes fields) is run through ``en_core_web_sm`` and spans labeled ``PERSON``
  or ``ORG`` are replaced with ``[REDACTED]``.

``scrub(data)`` walks a parsed record dict and returns a scrubbed copy with the
same structure. ``scrub_text(s)`` applies the same two layers to a single
string (used for intake responses).
"""

import re

REDACTED = "[REDACTED]"

# Minimum length for a string to be considered free-text worth NER scrubbing.
NER_MIN_LENGTH = 20

# --------------------------------------------------------------------------- #
# Layer 2 — regex patterns
# --------------------------------------------------------------------------- #
# Order matters: MRN/SSN/phone before the bare ZIP rule so longer digit runs
# are consumed first.
_REGEXES = [
    # MRN: 1234567  (label + digits)
    re.compile(r"\bMRN\s*[:#]?\s*\d{4,}\b", re.IGNORECASE),
    # SSN 123-45-6789
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    # Email
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    # US phone: (123) 456-7890 / 123-456-7890 / 123.456.7890 / +1 123 456 7890
    re.compile(
        r"\b(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b"
    ),
    # Standalone US ZIP (5 digits, optional +4)
    re.compile(r"\b\d{5}(?:-\d{4})?\b"),
]

# Lazy-loaded spaCy pipeline (None until first use; False if unavailable).
_NLP = None


def _get_nlp():
    """Load and cache the spaCy model. Returns the pipeline or None on failure."""
    global _NLP
    if _NLP is not None:
        return _NLP or None
    try:
        import spacy

        _NLP = spacy.load("en_core_web_sm")
    except Exception as exc:  # model missing or spaCy not installed
        raise RuntimeError(
            "spaCy model 'en_core_web_sm' is not available. Install it with:\n"
            "    python -m spacy download en_core_web_sm"
        ) from exc
    return _NLP


def _apply_regex(text):
    """Apply all Layer-2 regex replacements to a string."""
    for pattern in _REGEXES:
        text = pattern.sub(REDACTED, text)
    return text


def _apply_ner(text):
    """Apply Layer-3 NER redaction to a string (PERSON / ORG spans)."""
    if len(text) <= NER_MIN_LENGTH:
        return text
    if REDACTED in text and text.strip() == REDACTED:
        return text
    nlp = _get_nlp()
    if nlp is None:
        return text
    doc = nlp(text)
    redactions = [
        (ent.start_char, ent.end_char)
        for ent in doc.ents
        if ent.label_ in ("PERSON", "ORG")
    ]
    if not redactions:
        return text
    # Replace from the end so earlier offsets stay valid.
    for start, end in sorted(redactions, reverse=True):
        text = text[:start] + REDACTED + text[end:]
    return text


def scrub_text(text):
    """Run Layer 2 (regex) and Layer 3 (NER) over a single string."""
    if not text or not isinstance(text, str):
        return text
    text = _apply_regex(text)
    text = _apply_ner(text)
    return text


def _scrub_value(value):
    """Recursively scrub a value of any JSON-like type, preserving structure."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {k: _scrub_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_value(v) for v in value]
    return value


def scrub(data):
    """Scrub a parsed record dict and return a structurally identical copy.

    This is the function ``analyzer.py`` calls as the first step after parsing.
    The returned dict — not the raw parsed dict — is what flows downstream.
    """
    return _scrub_value(data)


# --------------------------------------------------------------------------- #
# PDF free-text scrubbing
# --------------------------------------------------------------------------- #
# The PDF path produces column-dropped clinical *text* rather than a structured
# dict. The structural column-drop (in pdf_parser) removes the provider/org
# columns; this function removes residual identifiers from the remaining text.

# Major national reference labs whose brand names can appear inside result-note
# narratives (not just the dropped Organization column).
_LAB_BRANDS = re.compile(
    r"\b(?:Quest(?:\s+Diagnostics)?|LabCorp|Labcorp|ARUP|Mayo\s+Clinic\s+Laboratories)\b"
)

# Provider credential pattern, e.g. "Melissa Antonik, MD".
_PROVIDER_CRED = re.compile(
    r"\b[A-Z][A-Za-z'.-]+(?:\s+[A-Z][A-Za-z'.-]+){0,3},?\s+"
    r"(?:MD|DO|RN|NP|PA-?C?|MPH|PharmD|DDS|DPM|FNP)\b"
)

# Healthcare-organization name with a telltale suffix.
_ORG_SUFFIX = re.compile(
    r"\b[A-Z][A-Za-z&'. ]*?"
    r"(?:Diagnostics|Laborator(?:y|ies)|Hospital|Medical\s+Center|Clinic|"
    r"Health(?:care|\s+System)?|Pathology|Imaging|Radiology)\b[A-Za-z &]*"
)

# DOB line.
_DOB = re.compile(r"DOB:\s*\d{1,2}/\d{1,2}/\d{4}", re.IGNORECASE)


def scrub_pdf_text(clinical_text, raw_text):
    """Scrub column-dropped PDF clinical text into a de-identified string.

    ``raw_text`` is the full extracted text, used only to locate the patient's
    own name and city so every occurrence can be redacted from
    ``clinical_text``. It is never returned or sent anywhere.
    """
    text = clinical_text

    # Separate glued tokens ("2026Melissa" -> "2026 Melissa", "completedNon" ->
    # "completed Non") so NER and the patterns below can see whole words.
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)

    # Patient name, taken from the export header "Data Portability for <name>".
    m = re.search(r"Data Portability for ([A-Za-z' -]+)", raw_text)
    if m:
        for token in re.split(r"\s+", m.group(1).strip()):
            if len(token) > 2:
                text = re.sub(r"\b" + re.escape(token) + r"\b", REDACTED, text, flags=re.IGNORECASE)

    # Patient city, taken from a "CITY, ST 12345" demographics line.
    for cm in re.finditer(r"([A-Z][A-Z .'-]{2,}),\s*[A-Z]{2}\s+\d{5}", raw_text):
        city = cm.group(1).strip()
        if city.upper() != "USA":
            text = re.sub(re.escape(city), REDACTED, text, flags=re.IGNORECASE)

    # DOB (the age bucket is computed separately by the parser).
    text = _DOB.sub("DOB: " + REDACTED, text)

    # Layer 2 — regex (SSN, phone, email, zip, MRN).
    text = _apply_regex(text)

    # Provider credentials, org names, and national-lab brands.
    text = _PROVIDER_CRED.sub(REDACTED, text)
    text = _ORG_SUFFIX.sub(REDACTED, text)
    text = _LAB_BRANDS.sub(REDACTED, text)

    # Layer 3 — NER mop-up over the whole text (chunked for spaCy's max length).
    nlp = _get_nlp()
    if nlp is None:
        return text
    pieces = []
    for start in range(0, len(text), 90000):
        doc = nlp(text[start:start + 90000])
        s = doc.text
        spans = [
            (e.start_char, e.end_char)
            for e in doc.ents
            if e.label_ in ("PERSON", "ORG", "GPE", "LOC", "FAC")
        ]
        for a, b in sorted(spans, reverse=True):
            s = s[:a] + REDACTED + s[b:]
        pieces.append(s)
    return "".join(pieces)
