Build a local CLI tool called `health-analyzer` in Python. Here is the full specification — scaffold the entire project structure first, then implement each module in order.

---

## What This Tool Does

A personal health record analyzer that:
1. Parses an exported medical record file (XML, PDF, or JSON)
2. Scrubs all personally identifiable information before anything is processed or sent anywhere
3. Collects patient-reported symptoms, conditions, and goals via interactive CLI prompts
4. Sends the scrubbed, structured data to the Anthropic API for analysis
5. Writes a plain-language health insights report to a local markdown file

Everything runs locally. The only outbound call is to the Anthropic API with fully scrubbed data.

---

## Project Structure

Scaffold this exact structure before writing any implementation:

```
health-analyzer/
├── main.py
├── parsers/
│   ├── __init__.py
│   ├── ccda_parser.py
│   ├── pdf_parser.py
│   └── json_parser.py
├── scrubber.py
├── intake.py
├── analyzer.py
├── report.py
├── requirements.txt
├── .env.example
└── README.md
```

---

## Input Formats

Support three formats and auto-detect based on file extension and content sniffing:

### 1. CCDA/CCD XML (primary format — implement this first)
The standard export from athenaHealth and most major EHRs (Epic MyChart, Cerner, etc.). The file is typically named something like `AmbulatorySum mary_2024-01-01.xml`. This is HL7 CCDA R2.1 format.

From the XML, extract and structure the following sections:
- **Results** — lab and blood work: test name, value, unit, reference range, H/L flag, date drawn
- **Problems** — active diagnosis/condition list with onset dates
- **Medications** — name, dose, frequency, start date
- **Allergies** — substance and reaction
- **Vitals** — weight, height, BMI, blood pressure, heart rate with dates
- **Procedures** — notable procedures with dates
- **Immunizations** — vaccine name and date

If a section is missing or empty, store an empty list for that key — do not crash.

Key XML namespaces to handle: `urn:hl7-org:v3` and `urn:hl7-org:sdtc`. Use `lxml` for parsing.

### 2. PDF (fallback)
Use `pdfplumber` to extract all text, then use heuristic pattern matching to identify lab result blocks (look for patterns like `Test Name ... Value ... Reference Range`), problem lists, and medication lists. Store whatever can be extracted — partial results are fine.

### 3. JSON (secondary fallback)
A flat or nested JSON from Apple Health exports or similar. Parse best-effort and map to the same output schema as the CCDA parser.

All three parsers must return a single standardized Python dict with these top-level keys:
`labs`, `problems`, `medications`, `allergies`, `vitals`, `procedures`, `immunizations`

---

## PII Scrubbing (`scrubber.py`)

This module must run on all extracted data before anything else touches it. Call `scrubber.scrub(parsed_data)` in `analyzer.py` as the very first step after parsing.

### Three-layer approach:

**Layer 1 — Structural removal at parse time (CCDA)**
In `ccda_parser.py`, never extract the following XML tags into the output dict:
- `<given>`, `<family>` (patient name)
- `<birthTime>` — instead compute approximate age bucket: "30s", "40s", "50s", etc., from the value and today's date, and store only that
- `<id>` elements at the patient level (MRN, SSN, account numbers)
- `<addr>`, `<telecom>` (address, phone, email)
- Provider `<name>` elements — replace with `"Your Provider"`
- Organization/clinic names — replace with `"Your Clinic"`

**Layer 2 — Regex scrubbing**
In `scrubber.py`, run the fully assembled data dict (converted to a JSON string) through regex replacements for:
- SSN: `\d{3}-\d{2}-\d{4}` → `[REDACTED]`
- Phone: common US formats → `[REDACTED]`
- Email: standard email regex → `[REDACTED]`
- US zip codes appearing standalone: `\b\d{5}(-\d{4})?\b` → `[REDACTED]`
- MRN patterns like `MRN: 1234567` → `[REDACTED]`

**Layer 3 — spaCy NER on free-text fields**
Load `en_core_web_sm`. For any string values in the data dict that are longer than 20 characters (i.e., narrative/notes fields), run spaCy NER and replace spans labeled `PERSON` or `ORG` with `[REDACTED]`.

The scrubbed dict — not the raw parsed dict — is what gets used everywhere downstream: in the prompt, in terminal output, and in the written report file.

---

## Patient Intake (`intake.py`)

After parsing and scrubbing, run an interactive CLI prompt sequence using `rich` for formatting. Collect:

1. **Current conditions** — "List any conditions or diagnoses you're aware of (comma-separated, or press Enter to skip):"
2. **Current medications/supplements** — "Any medications or supplements not already in your record? (comma-separated, or Enter to skip):"
3. **How you feel right now** — "How are you feeling lately? Describe energy, sleep, digestion, mood — anything relevant (free text):"
4. **New symptoms or concerns** — "Any new symptoms or concerns since your last visit? (free text, or Enter to skip):"
5. **Goals** — "What are your main health goals right now? e.g. lose weight, improve energy, lower blood pressure (free text):"

Return a dict with keys: `conditions`, `supplements`, `current_feeling`, `new_symptoms`, `goals`

Run the NER scrubber from `scrubber.py` over the intake responses as well before storing.

---

## Analysis Engine (`analyzer.py`)

Use the `anthropic` Python SDK. Model: `claude-opus-4-6`. Max tokens: 4096.

Load `ANTHROPIC_API_KEY` from `.env` via `python-dotenv`.

### System prompt:
```
You are a health education assistant. You receive structured, de-identified medical record data and patient-reported context. Your job is to produce a clear, actionable, plain-language health summary written for the patient themselves — not for a physician. You are NOT providing medical advice or diagnosis. You are helping the patient understand their own data so they can have a better conversation with their doctor. Always recommend they discuss any findings or changes with their healthcare provider before acting on them.
```

### User prompt structure:
Build the prompt programmatically from the scrubbed data and intake responses. Include all of the following clearly labeled sections:

```
PATIENT CONTEXT
- Approximate age: {age_bucket}
- Patient-reported conditions: {intake.conditions}
- Patient-reported medications/supplements: {intake.supplements}
- How patient currently feels: {intake.current_feeling}
- New symptoms or concerns: {intake.new_symptoms}
- Patient goals: {intake.goals}

LAB RESULTS
{for each lab: test name | value | unit | reference range | H/L flag | date}

VITALS HISTORY
{weight, BMI, blood pressure, heart rate with dates}

ACTIVE PROBLEM LIST
{list of diagnoses with onset dates}

CURRENT MEDICATIONS
{list of medications with dose and frequency}

ALLERGIES
{list}
```

If a section is empty, include the label and write "None on record."

If the same lab test appears on multiple dates, list all occurrences so Claude can identify trends.

### Requested output sections — instruct Claude to produce exactly these, in order, with these markdown headers:

```
## Blood Work Summary
## Trends Over Time
## Things to Watch
## Nutrition & Diet Suggestions
## Activity & Lifestyle
## Questions to Ask Your Doctor
## What Looks Good
```

---

## Report Writer (`report.py`)

Write the Claude response to a markdown file named `health_report_YYYY-MM-DD.md` in the current working directory.

Prepend this disclaimer block at the very top of the file, before the Claude output:

```markdown
> **Disclaimer:** This report was generated by an AI assistant for personal educational use
> only. It is not medical advice and does not constitute a diagnosis or treatment
> recommendation. Always discuss your health data and any changes with your doctor or
> licensed healthcare provider before taking action.
```

After writing the file, print the full report to the terminal using `rich`'s markdown renderer.

---

## CLI Entry Point (`main.py`)

```
usage: python main.py <path-to-record-file> [--labs-only] [--compare <path-to-second-file>]
```

- **Default**: parse → scrub → intake → analyze → report
- **`--labs-only`**: skip the interactive intake prompts and generate only the Blood Work Summary section
- **`--compare <file2>`**: parse and scrub both files, diff the lab values between them (show what changed, what improved, what worsened), skip intake, write a comparison report

Print a clear error and exit gracefully if the file is not found, the format is unrecognized, or the API call fails. Never print a raw stack trace to the user.

---

## Dependencies (`requirements.txt`)

```
anthropic
lxml
pdfplumber
spacy
rich
python-dotenv
```

Include a note in the README that after installing requirements, the user must run:
```
python -m spacy download en_core_web_sm
```

---

## `.env.example`

```
ANTHROPIC_API_KEY=your_key_here
```

---

## README

Write a README that covers:

1. **What this is** — a local, personal health record analyzer. Not a medical device. Not medical advice.
2. **Privacy model** — raw data never leaves the machine. The only outbound call is to the Anthropic API, which receives only scrubbed, de-identified data. No names, no DOB, no MRN.
3. **How to export your records from athenaHealth** — log into the patient portal → Tasks and Tools → Download Health Data → select a date range → download. You will receive both a PDF and an XML file in a zip. Feed the tool the XML for best results.
4. **How to export from Epic MyChart** — Health → Download My Record → CCDA format.
5. **Install and run instructions** — `pip install -r requirements.txt`, download spaCy model, add API key to `.env`, then `python main.py your_record.xml`
6. **Supported formats** — CCDA XML (athenaHealth, Epic, Cerner), PDF (any), JSON (Apple Health)

---

## Implementation Order

1. Scaffold all files and directories with stubs
2. `parsers/ccda_parser.py` — full implementation with structural PII removal
3. `scrubber.py` — regex + spaCy NER layer
4. `parsers/pdf_parser.py` — pdfplumber extraction
5. `parsers/json_parser.py` — JSON fallback
6. `intake.py` — interactive CLI prompts
7. `analyzer.py` — prompt builder + Anthropic API call
8. `report.py` — markdown writer + terminal renderer
9. `main.py` — CLI entry point with all flags
10. `requirements.txt`, `.env.example`, `README.md`
