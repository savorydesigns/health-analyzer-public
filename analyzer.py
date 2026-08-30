"""Analysis engine — builds the prompt and calls the Anthropic API.

The scrubbed record (never the raw parsed dict) and the scrubbed intake
responses are assembled into a clearly-labeled prompt and sent to Claude. The
model returns a plain-language, patient-facing health summary.
"""

import os

from dotenv import load_dotenv

MODEL = "claude-opus-4-8"
MAX_TOKENS = 4096

# Selectable models, with one-line descriptions for the GUI dropdown.
MODELS = [
    {"id": "claude-opus-4-8", "name": "Opus 4.8", "desc": "Complex projects, Agents, Coding"},
    {"id": "claude-sonnet-4-6", "name": "Sonnet 4.6", "desc": "Everyday tasks, Writing, Cost-efficient"},
    {"id": "claude-haiku-4-5", "name": "Haiku 4.5", "desc": "Fastest, Lowest cost, High volume"},
]

# Guidance reused across every analysis prompt: weigh the most recent values
# first, then interpret them against the patient's own trend rather than only
# the population reference range.
RECENCY_GUIDANCE = (
    "HOW TO PRIORITIZE:\n"
    "1. Lead with the MOST RECENT labs and vitals — they are the primary "
    "picture of how the patient is doing right now.\n"
    "2. Then compare each recent value against the patient's own history/trend "
    "over time (improving, worsening, or stable).\n"
    "3. Reference ranges are population averages; a person's personal normal can "
    "sit slightly outside a standard range. Weigh the patient's own baseline and "
    "the direction of change, not just whether a value lands inside the range. "
    "Treat a value as notable mainly when it is out of range AND has moved away "
    "from the patient's own baseline."
)

SYSTEM_PROMPT = (
    "You are a health education assistant. You receive structured, "
    "de-identified medical record data and patient-reported context. Your job "
    "is to produce a clear, actionable, plain-language health summary written "
    "for the patient themselves — not for a physician. You are NOT providing "
    "medical advice or diagnosis. You are helping the patient understand their "
    "own data so they can have a better conversation with their doctor. Always "
    "recommend they discuss any findings or changes with their healthcare "
    "provider before acting on them."
)

OUTPUT_SECTIONS = [
    "## Blood Work Summary",
    "## Trends Over Time",
    "## Things to Watch",
    "## Nutrition & Diet Suggestions",
    "## Activity & Lifestyle",
    "## Questions to Ask Your Doctor",
    "## What Looks Good",
]


class AnalyzerError(Exception):
    """Raised for configuration or API problems the CLI should report cleanly."""


def _get_client():
    """Load the API key from .env and return an Anthropic client."""
    load_dotenv()
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key or api_key == "your_key_here":
        raise AnalyzerError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add "
            "your key (get one at https://console.anthropic.com)."
        )
    try:
        import anthropic
    except ImportError as exc:
        raise AnalyzerError(
            "The 'anthropic' package is not installed. Run: "
            "pip install -r requirements.txt"
        ) from exc
    return anthropic.Anthropic(api_key=api_key)


# --------------------------------------------------------------------------- #
# Prompt section builders
# --------------------------------------------------------------------------- #

def _fmt(value, fallback="?"):
    return value if value not in (None, "") else fallback


def _patient_context(intake, age_bucket):
    # An explicitly entered age takes precedence over the record-derived bucket.
    age = intake.get("age") or age_bucket
    lines = [
        "PATIENT CONTEXT",
        f"- Sex: {_fmt(intake.get('sex'), 'Not provided')}",
        f"- Age: {_fmt(age, 'unknown')}",
        f"- Patient-reported conditions: {_fmt(intake.get('conditions'), 'None reported')}",
        f"- Patient-reported CURRENT medications/supplements: "
        f"{_fmt(intake.get('current_medications'), 'None reported')}",
        f"- How patient currently feels: {_fmt(intake.get('current_feeling'), 'Not reported')}",
        f"- New symptoms or concerns: {_fmt(intake.get('new_symptoms'), 'None reported')}",
        f"- Patient goals: {_fmt(intake.get('goals'), 'Not reported')}",
    ]
    if intake.get("current_medications"):
        lines.append(
            "- NOTE: The current medications listed above are authoritative and "
            "reflect what the patient takes NOW. The medication list in the "
            "record may be outdated (doctors change prescriptions and the patient "
            "may have stopped some). Defer to the patient's current list, and "
            "treat record-only medications as historical unless the patient "
            "confirmed them."
        )
    return "\n".join(lines)


def _lab_results(labs):
    if not labs:
        return "LAB RESULTS\nNone on record."
    lines = ["LAB RESULTS"]
    for lab in labs:
        lines.append(
            f"- {_fmt(lab.get('test'))} | {_fmt(lab.get('value'))} | "
            f"{_fmt(lab.get('unit'), '')} | ref {_fmt(lab.get('reference_range'), 'n/a')} | "
            f"flag {_fmt(lab.get('flag'), '-')} | {_fmt(lab.get('date'), 'no date')}"
        )
    return "\n".join(lines)


def _vitals_history(vitals):
    if not vitals:
        return "VITALS HISTORY\nNone on record."
    lines = ["VITALS HISTORY"]
    for v in vitals:
        lines.append(
            f"- {_fmt(v.get('measure'))}: {_fmt(v.get('value'))} "
            f"{_fmt(v.get('unit'), '')} ({_fmt(v.get('date'), 'no date')})"
        )
    return "\n".join(lines)


def _problem_list(problems):
    if not problems:
        return "ACTIVE PROBLEM LIST\nNone on record."
    lines = ["ACTIVE PROBLEM LIST"]
    for p in problems:
        onset = _fmt(p.get("onset_date"), "onset unknown")
        lines.append(f"- {_fmt(p.get('problem'))} (onset: {onset})")
    return "\n".join(lines)


def _medications(meds):
    if not meds:
        return "CURRENT MEDICATIONS\nNone on record."
    lines = ["CURRENT MEDICATIONS"]
    for m in meds:
        lines.append(
            f"- {_fmt(m.get('name'))} | dose {_fmt(m.get('dose'), 'n/a')} | "
            f"frequency {_fmt(m.get('frequency'), 'n/a')}"
        )
    return "\n".join(lines)


def _allergies(allergies):
    if not allergies:
        return "ALLERGIES\nNone on record."
    lines = ["ALLERGIES"]
    for a in allergies:
        reaction = _fmt(a.get("reaction"), "reaction unknown")
        lines.append(f"- {_fmt(a.get('substance'))} ({reaction})")
    return "\n".join(lines)


def _output_instructions(labs_only=False):
    if labs_only:
        return (
            f"{RECENCY_GUIDANCE}\n\n"
            "Produce ONLY the following section, with this exact markdown header:\n"
            "## Blood Work Summary\n\n"
            "Explain the lab results in plain language: what each notable value "
            "means, which are in or out of range, how the most recent results "
            "compare to earlier ones, and what the patient might ask their doctor "
            "about. Do not include any other sections."
        )
    sections = "\n".join(OUTPUT_SECTIONS)
    return (
        f"{RECENCY_GUIDANCE}\n\n"
        "Produce exactly these sections, in this order, using these exact "
        "markdown headers:\n"
        f"{sections}\n\n"
        "Write for the patient in plain language. Be specific and reference "
        "their actual values where relevant. If a lab test appears on multiple "
        "dates, lead with the latest value and then describe the trend."
    )


def build_prompt(record, intake, labs_only=False):
    """Assemble the full user prompt from a scrubbed record and intake dict."""
    parts = [
        _patient_context(intake, record.get("age_bucket")),
        _lab_results(record.get("labs", [])),
        _vitals_history(record.get("vitals", [])),
        _problem_list(record.get("problems", [])),
        _medications(record.get("medications", [])),
        _allergies(record.get("allergies", [])),
        _output_instructions(labs_only=labs_only),
    ]
    return "\n\n".join(parts)


def build_comparison_prompt(record_a, record_b, label_a, label_b):
    """Assemble a prompt comparing lab values between two scrubbed records."""
    diff = diff_labs(record_a.get("labs", []), record_b.get("labs", []))
    lines = [
        "You are comparing two sets of de-identified lab results for the same "
        f"patient: an earlier file ({label_a}) and a later file ({label_b}).",
        "",
        "LAB VALUE CHANGES",
    ]
    if not diff:
        lines.append("No comparable lab tests were found in both files.")
    else:
        for d in diff:
            lines.append(
                f"- {d['test']}: {d['old_value']} -> {d['new_value']} "
                f"{d.get('unit') or ''} (ref {d.get('reference_range') or 'n/a'})"
            )
    lines += [
        "",
        "Produce a comparison report with these exact markdown headers, in order:",
        "## What Changed",
        "## What Improved",
        "## What Worsened",
        "## Questions to Ask Your Doctor",
        "",
        "Write for the patient in plain language. Base 'improved' / 'worsened' "
        "on movement relative to the reference range, and say when direction is "
        "ambiguous.",
    ]
    return "\n".join(lines)


def diff_labs(labs_a, labs_b):
    """Match labs by test name across two records and report value changes."""
    def latest_by_name(labs):
        index = {}
        for lab in labs:
            name = (lab.get("test") or "").strip().lower()
            if name:
                index[name] = lab  # later entries win
        return index

    a_index = latest_by_name(labs_a)
    b_index = latest_by_name(labs_b)
    diffs = []
    for name in sorted(set(a_index) & set(b_index)):
        a, b = a_index[name], b_index[name]
        if a.get("value") == b.get("value"):
            continue
        diffs.append(
            {
                "test": b.get("test") or a.get("test"),
                "old_value": _fmt(a.get("value")),
                "new_value": _fmt(b.get("value")),
                "unit": b.get("unit") or a.get("unit"),
                "reference_range": b.get("reference_range") or a.get("reference_range"),
            }
        )
    return diffs


# --------------------------------------------------------------------------- #
# API call
# --------------------------------------------------------------------------- #

def analyze(record, intake, labs_only=False, model=MODEL):
    """Run the standard (or labs-only) analysis and return the markdown report."""
    prompt = build_prompt(record, intake, labs_only=labs_only)
    return _call(prompt, model=model)


def analyze_comparison(record_a, record_b, label_a, label_b, model=MODEL):
    """Run the two-file comparison analysis and return the markdown report."""
    prompt = build_comparison_prompt(record_a, record_b, label_a, label_b)
    return _call(prompt, model=model)


def build_text_prompt(scrubbed_text, age_bucket, intake, labs_only=False):
    """Assemble a prompt around de-identified free text (PDF fallback path).

    The text is extracted from a PDF with the PII columns dropped and then
    scrubbed, so it is messy and may contain ``[REDACTED]`` markers. Claude is
    asked to read it directly, pull out the clinical data, and produce the
    report.
    """
    context = _patient_context(intake, age_bucket)
    instructions = _output_instructions(labs_only=labs_only)
    return (
        f"{context}\n\n"
        "DE-IDENTIFIED MEDICAL RECORD TEXT\n"
        "The text below was extracted from a PDF export. It is de-identified "
        "(provider names, facilities, and personal identifiers were removed and "
        "may appear as [REDACTED]) and the table formatting is imperfect, so "
        "values, units, reference ranges, and dates may be split across lines. "
        "Read it carefully and reconstruct the lab results, vitals, problems, "
        "medications, allergies, and immunizations as best you can. If the same "
        "lab test appears on multiple dates, note the trend. Ignore [REDACTED] "
        "markers and any garbled fragments.\n"
        "----- BEGIN RECORD TEXT -----\n"
        f"{scrubbed_text}\n"
        "----- END RECORD TEXT -----\n\n"
        f"{instructions}"
    )


def analyze_text(scrubbed_text, age_bucket, intake, labs_only=False, model=MODEL):
    """Run analysis over de-identified free text and return the markdown report."""
    prompt = build_text_prompt(scrubbed_text, age_bucket, intake, labs_only=labs_only)
    return _call(prompt, model=model)


def _call(prompt, model=MODEL):
    """Send the assembled prompt to Claude and return the text response."""
    client = _get_client()
    kwargs = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": prompt}],
    }
    # Adaptive thinking is supported on Opus/Sonnet/Fable but not Haiku 4.5.
    if model.startswith(("claude-opus", "claude-sonnet", "claude-fable")):
        kwargs["thinking"] = {"type": "adaptive"}
    try:
        message = client.messages.create(**kwargs)
    except Exception as exc:  # network, auth, rate limit, etc.
        raise AnalyzerError(f"The analysis request failed: {exc}") from exc

    text = "".join(
        block.text for block in message.content if getattr(block, "type", None) == "text"
    )
    if not text.strip():
        raise AnalyzerError("The model returned an empty response.")
    return text
