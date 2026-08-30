"""Parsers for medical record exports (CCDA XML, PDF, JSON).

Every parser exposes a ``parse(path)`` function that returns a standardized
dict with these top-level keys::

    labs, problems, medications, allergies, vitals, procedures, immunizations

plus ``age_bucket`` (e.g. "40s") when a birth date is available. Sections that
are missing or empty are returned as empty lists rather than raising.
"""

from .ccda_parser import parse as parse_ccda
from .pdf_parser import parse as parse_pdf
from .json_parser import parse as parse_json

__all__ = ["parse_ccda", "parse_pdf", "parse_json", "empty_record"]


def empty_record():
    """Return a standardized record dict with all sections empty."""
    return {
        "age_bucket": None,
        "labs": [],
        "problems": [],
        "medications": [],
        "allergies": [],
        "vitals": [],
        "procedures": [],
        "immunizations": [],
    }
