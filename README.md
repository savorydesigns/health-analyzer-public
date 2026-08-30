# health-analyzer

A local, personal command-line tool that reads your exported medical records,
strips out all personally identifiable information, and produces a clear,
plain-language summary of your health data to help you have a better
conversation with your doctor.

> **This is not a medical device and does not provide medical advice.** It is an
> educational tool. Always discuss your health data and any changes with a
> licensed healthcare provider before acting on them.

**Launch the desktop app (Electron — Savory Health):**

```bash
pip install -r requirements.txt          # one-time: Python pipeline
python -m spacy download en_core_web_sm   # one-time: NER model
cd electron && npm install                # one-time: Electron UI
npm start                                 # run it
```

The Electron app is the primary UI (SavoryUI-styled). It shells out to the same
Python pipeline via `backend.py`, so Python + the requirements above must be
installed. A legacy Tkinter UI (`python gui.py`) and the CLI still work — see
[command line](#command-line).

(First time with the Python side? See [one-time setup](#install).)

## How to run

Run everything from the project folder. If you haven't set up yet, do the
[one-time setup](#install) first (install dependencies, download the spaCy
model, and put your API key in `.env`).

```bash
# First-time setup (run once)
pip install -r requirements.txt
python -m spacy download en_core_web_sm
cp .env.example .env        # on Windows: copy .env.example .env
# then edit .env and paste your Anthropic API key
```

### Desktop app (GUI)

Prefer clicking to typing? Launch the graphical version:

```bash
python gui.py
```

It walks you through the same pipeline on screen: choose a file (drag-and-drop
or browse), enter your API key, and pick a model. You can optionally add
context — sex, age, conditions, your **current** medications (entered as
name / dose / frequency rows that override what's in the record), and how you're
feeling. Then watch progress, **review and edit the de-identified data before
it's sent**, and read the report. Your key can be remembered in `.env`.

You can choose the model from a dropdown:

- **Opus 4.8** — complex projects, agents, coding (most capable)
- **Sonnet 4.6** — everyday tasks, writing, cost-efficient
- **Haiku 4.5** — fastest, lowest cost, high volume

Drag-and-drop needs one optional package (the "Browse" button always works
without it):

```bash
pip install tkinterdnd2
```

### Command line

For the terminal version, use the commands below.

```bash
# Full analysis: asks you a few intake questions, produces all 7 report sections
python main.py your_record.pdf

# Labs only: skips the intake questions, produces just the Blood Work Summary
python main.py your_record.pdf --labs-only

# Compare two records (CCDA XML or JSON only): what changed / improved / worsened
python main.py earlier_record.xml --compare later_record.xml

# Skip the privacy-review step (not recommended)
python main.py your_record.pdf --no-review
```

Quote the file path if it contains spaces (e.g. `python main.py "my record.pdf"`).

The report is written to `health_report_YYYY-MM-DD.md` (or
`health_comparison_YYYY-MM-DD.md` for a comparison) in the current folder and
also printed to the terminal.

| Flag | Effect |
| --- | --- |
| _(none)_ | Full pipeline: parse → scrub → privacy review → intake → analyze → report |
| `--labs-only` | Skip the interactive intake; output only the Blood Work Summary |
| `--compare SECOND_FILE` | Diff lab values between two structured (XML/JSON) records |
| `--no-review` | Skip the step that lets you inspect the de-identified data before sending |

## How it works

Everything runs locally. The only outbound network call is to the Anthropic API,
and it only ever receives **de-identified** data.

1. **Parse** — the input file is auto-detected (CCDA XML, PDF, or JSON) and the
   clinical data is extracted. For PDFs, the provider/organization columns are
   dropped by position so they're never even read.
2. **Scrub** — the data passes through three PII-removal layers (structural
   field removal, regex, and local spaCy name/place detection). Identifiers
   become `[REDACTED]`. See [Privacy model](#privacy-model) for details.
3. **Privacy review** — the exact de-identified payload is written to
   `scrubbed_review.txt` and opened in your editor. Nothing has been sent yet:
   you can read it, edit/redact anything by hand, then continue — or cancel.
   (Skip with `--no-review`.)
4. **Intake** — a short set of questions about how you're feeling, symptoms, and
   goals. Your answers are scrubbed too. (Skipped with `--labs-only`.)
5. **Analyze** — the approved de-identified data plus your intake are sent to
   Claude, which returns a plain-language summary.
6. **Report** — the summary is saved to a dated markdown file (with a medical
   disclaimer prepended) and printed to the terminal. The review scratch file is
   deleted.

## Privacy model

Your raw records **never leave your machine.** The tool runs entirely locally,
and the *only* outbound network call is to the Anthropic API — which receives
**only de-identified data**:

- **Layer 1 (structural):** identifying fields are removed at the source.
  - *CCDA XML:* your name, full date of birth (only a coarse age bucket like
    "40s" is kept), MRN/SSN, address, phone, email, and provider/clinic names
    are never extracted.
  - *PDF:* the provider/organization columns that EHR exports place beside the
    clinical data (provider name, lab name, lab address, lab phone) are dropped
    by position before anything is read, and your date of birth is converted to
    an age bucket.
- **Layer 2 (regex):** the data is swept for SSNs, phone numbers, emails, ZIP
  codes, MRN patterns, provider credentials (e.g. "… , MD"), and national-lab
  brand names, which are replaced with `[REDACTED]`.
- **Layer 3 (NER):** free-text fields and your intake answers are run through a
  local spaCy model that redacts any remaining person, organization, or place
  names.

No names, no date of birth, no MRN — only scrubbed clinical values and the
context you choose to type — are ever sent for analysis.

## Supported formats

- **CCDA XML** — athenaHealth, Epic MyChart, Cerner, and most major EHRs (best
  results, strongest PII protection)
- **PDF** — EHR "Data Portability" / visit-summary PDFs (athenaHealth, Privia,
  etc.). The clinical text is extracted with the provider/organization columns
  dropped, scrubbed, and read by the model directly. Extraction is best-effort
  and the report notes when table formatting was imperfect.
- **JSON** — Apple Health exports and similar (best-effort)

> If your portal offers a CCDA / XML download, prefer it over the PDF — the data
> is cleaner and the PII removal is structural rather than text-based.

## Install

Requires Python 3.10+.

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_sm
```

Then add your Anthropic API key:

```bash
cp .env.example .env        # on Windows: copy .env.example .env
# edit .env and set ANTHROPIC_API_KEY (get one at https://console.anthropic.com)
```

## How to export your records

### athenaHealth
Log into the patient portal → **Tasks and Tools** → **Download Health Data** →
select a date range → download. You'll receive a zip with both a PDF and an XML
file. **Feed the tool the XML for best results.**

### Epic MyChart
**Health** → **Download My Record** → choose the **CCDA** format.

## A note on your data

Generated reports (`health_report_*.md`) and any record files (`*.xml`, `*.pdf`,
`*.json`) are git-ignored so your health data is never accidentally committed.
Your `.env` (API key) is git-ignored too.
