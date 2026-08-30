"""PDF fallback parser.

PDFs have no reliable field structure, so the structured-dict approach used for
CCDA XML cannot guarantee PII removal here. Instead, this parser extracts the
clinical text while **structurally dropping the right-hand PII columns** that
EHR exports (e.g. athenaHealth / Privia "Data Portability") place after the
clinical data — ``LastModifiedBy`` (provider name), ``Organization Detail``
(lab name + address + phone), and audit timestamps.

It returns the raw full text plus the column-dropped clinical text and a coarse
age bucket. ``scrubber.scrub_pdf_text`` then applies regex + NER over the
column-dropped text, and ``analyzer.analyze_text`` sends the scrubbed text to
Claude, which reads the (messy but de-identified) text directly. This avoids
fragile row parsing while keeping the data safe.
"""

import re
from datetime import date

# Header words that mark the start of PII-bearing columns. Everything from the
# leftmost such column rightward is dropped.
_PII_HEADERS = ("LastModified", "Organization", "Provider", "Recorded")
# Drop words at x >= (leftmost PII header x - margin). The margin covers cases
# where a provider name's text starts slightly left of its column header.
_CUTOFF_MARGIN = 22


def parse(path):
    """Extract de-identifiable clinical text from a PDF.

    Returns a dict::

        {
          "age_bucket": "20s" | None,
          "clinical_text": <column-dropped text, pre-scrub>,
          "raw_text": <full extracted text, used only to locate the patient's
                       own name/city for redaction; never sent anywhere>,
        }
    """
    import pdfplumber

    raw_pages = []
    kept_lines = []
    cutoff_x = None

    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            raw_pages.append(page.extract_text() or "")
            words = page.extract_words(use_text_flow=False, keep_blank_chars=False)
            if not words:
                continue
            pii_xs = [w["x0"] for w in words if w["text"].startswith(_PII_HEADERS)]
            if pii_xs:
                cutoff_x = min(pii_xs) - _CUTOFF_MARGIN
            limit = cutoff_x if cutoff_x is not None else float("inf")
            rows = {}
            for w in words:
                if w["x0"] < limit:
                    # Bucket words into visual rows by vertical position.
                    rows.setdefault(round(w["top"] / 3), []).append((w["x0"], w["text"]))
            for key in sorted(rows):
                kept_lines.append(" ".join(t for _, t in sorted(rows[key])))

    raw_text = "\n".join(raw_pages)
    return {
        "age_bucket": _age_bucket_from_text(raw_text),
        "clinical_text": "\n".join(kept_lines),
        "raw_text": raw_text,
    }


def _age_bucket_from_text(raw_text):
    """Derive a decade age bucket from a 'DOB: MM/DD/YYYY' line, if present."""
    m = re.search(r"DOB:\s*(\d{1,2})/(\d{1,2})/(\d{4})", raw_text, flags=re.I)
    if not m:
        return None
    month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        dob = date(year, month, day)
    except ValueError:
        return None
    today = date.today()
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    if age < 0:
        return None
    if age < 10:
        return "under 10"
    return f"{(age // 10) * 10}s"
